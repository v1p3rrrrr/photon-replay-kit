"""Burst scanning (.craw, .zip, DNG folders), CLI argument assembly, subprocess execution, and reports."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import threading
import time
import zipfile

from . import KIT, UserError
from .schema import default_main_sliders, get_schema

state = {
    "running": False, "cmd": None, "log": [], "code": None,
    "out": None, "stem": None, "sweep_rel": None,
    "started": None, "finished": None,
}
lock = threading.Lock()


def build_argv(form):
    burst = (form.get("burst") or "").strip()
    if not burst:
        default_dir = KIT / "burst"
        if default_dir.exists():
            burst = str(default_dir)
        else:
            raise UserError("burst не выбран: укажите путь или положите кадры в папку burst/")
    burst = os.path.expanduser(burst)
    burst_p = Path(burst)
    if not burst_p.exists():
        raise UserError(f"не найден файл или папка: {burst}")

    out = (form.get("out") or "").strip() or "out"
    out_dir = Path(out) if Path(out).is_absolute() else KIT / out

    argv = [sys.executable, "-u", str(KIT / "replay_burst.py"), str(burst_p), "-o", str(out_dir)]
    for flag, val in (("--motion", form.get("motion")), ("--tone", form.get("tone")),
                      ("--rotation", form.get("rotation")), ("--cfa", form.get("cfa"))):
        val = (val or "").strip()
        if val:
            argv += [flag, val]

    sweep = form.get("sweep")
    sweep_key = sweep.get("key") if isinstance(sweep, dict) else None

    schema = get_schema(force_refresh=False)
    slider_defs = {s["id"]: s for s in (schema.get("main_sliders") or default_main_sliders())}
    for field_id, spec in slider_defs.items():
        if sweep_key == field_id:
            continue
        raw_val = form.get(field_id)
        if raw_val is None or str(raw_val).strip() == "":
            continue
        try:
            f_val = float(raw_val)
        except ValueError:
            raise UserError(f"{spec['flag']}: ожидалось число, получено {raw_val!r}")
        if abs(f_val - float(spec["default"])) > 1e-6:
            argv += [spec["flag"], f"{f_val:.6g}"]

    ns = (form.get("noise_s") or "").strip()
    no = (form.get("noise_o") or "").strip()
    if ns or no:
        if not (ns and no):
            raise UserError("--noise: укажите оба значения S и O (или оба пустыми)")
        try:
            float(ns), float(no)
        except ValueError:
            raise UserError("--noise: S и O должны быть числами")
        argv += ["--noise", ns, no]

    npo = (form.get("noise_profile_occurrence") or "").strip()
    if npo:
        if not npo.isdigit():
            raise UserError("--noise-profile-occurrence: целое число (0 или 1)")
        argv += ["--noise-profile-occurrence", npo]

    if form.get("fixed_noise") or (ns and no):
        argv += ["--fixed-noise"]
    if form.get("gainmap") and not sweep:
        argv += ["--gainmap"]
    if form.get("keep_intermediate"):
        argv += ["--keep-intermediate"]

    esd_lines = []
    esd_dict = form.get("esd4d_tunables") or {}
    for k, v in esd_dict.items():
        if k == sweep_key:
            continue
        esd_lines.append(f"{k}={v}")
    raw_tun = (form.get("tunables") or "").strip()
    if raw_tun:
        esd_lines.append(raw_tun)

    if esd_lines:
        out_dir.mkdir(parents=True, exist_ok=True)
        tun_file = out_dir / "tunables_last.txt"
        tun_file.write_text("\n".join(esd_lines) + "\n", encoding="utf-8", newline="\n")
        argv += ["--tunables", str(tun_file)]

    prefs_dict = form.get("post_prefs") or {}
    for k, v in prefs_dict.items():
        if k == sweep_key:
            continue
        argv += ["--pref", f"{k}={v}"]

    build = (form.get("build") or "").strip()
    if build:
        argv += ["--build", build]

    sweep_rel = None
    if isinstance(sweep, dict) and sweep:
        target = sweep.get("target")
        key = (sweep.get("key") or "").strip()
        name = re.sub(r'[<>:"/\\|?*\s]+', "_", (sweep.get("name") or key).strip())
        values = [str(v).strip() for v in (sweep.get("values") or []) if str(v).strip()]
        if target not in ("main", "esd4d", "post") or not key or not values:
            raise UserError("некорректные параметры автотеста (sweep)")
        argv += [
            "--sweep-target", target,
            "--sweep-key", key,
            "--sweep-name", name,
            "--sweep-values", ",".join(values),
        ]
        sweep_rel = f"sweeps/{name}"

    stem = re.sub(r"\.(zip|craw)$", "", burst_p.name, flags=re.I) if burst_p.is_file() else burst_p.name
    return argv, out_dir, stem, sweep_rel


def result_files(out_dir, stem):
    names = []
    for suffix in ("_replay.jpg", "_gain.png", "_replay.dng", "_report.json"):
        p = Path(out_dir) / (stem + suffix)
        if p.is_file():
            names.append(p.name)
    return names


def read_report_data(out_dir, stem):
    report_path = Path(out_dir) / f"{stem}_report.json"
    if report_path.is_file():
        try:
            return json.loads(report_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def read_jpg_exif(out_dir, stem, report_data=None):
    jpg_path = Path(out_dir) / f"{stem}_replay.jpg"
    if jpg_path.is_file():
        try:
            from PIL import Image
            with Image.open(jpg_path) as im:
                desc = im.getexif().get(270)
                if desc:
                    return str(desc)
        except Exception:
            pass
    if isinstance(report_data, dict):
        return report_data.get("exif_description") or ""
    return ""


def scan_roots():
    roots = [
        ("папка burst", KIT / "burst"),
        ("папка кита", KIT),
        ("папка кита/bursts", KIT / "bursts"),
        ("Downloads", Path.home() / "Downloads"),
    ]
    try:
        for user_dir in sorted(Path("/mnt/c/Users").glob("*")):
            dl = user_dir / "Downloads"
            if dl.is_dir():
                roots.append((f"Windows: {user_dir.name}/Downloads", dl))
    except OSError:
        pass
    return roots


def find_bursts():
    found, seen = [], set()
    for label, root in scan_roots():
        if not root.is_dir():
            continue

        # 1. CRAW burst archives
        try:
            craws = sorted(root.glob("*.craw"), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            craws = []
        for p in craws[:30]:
            if p in seen:
                continue
            try:
                with open(p, "rb") as fh:
                    if fh.read(4) != b"CRAW":
                        continue
                seen.add(p)
                found.append({
                    "path": str(p), "name": p.name, "frames": 0, "kind": "craw",
                    "mb": round(p.stat().st_size / 1e6, 1), "where": label,
                })
            except OSError:
                continue

        # 2. ZIP burst archives
        try:
            zips = sorted(root.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            zips = []
        for p in zips[:30]:
            if p in seen:
                continue
            try:
                with zipfile.ZipFile(p) as zf:
                    frames = sum(1 for n in zf.namelist() if re.search(r"_f\d\d\.dng$", n, re.I))
                if frames < 2:
                    continue
                seen.add(p)
                found.append({
                    "path": str(p), "name": p.name, "frames": frames, "kind": "zip",
                    "mb": round(p.stat().st_size / 1e6, 1), "where": label,
                })
            except (OSError, zipfile.BadZipFile, KeyError):
                continue

        # 3. Unpacked DNG folders
        candidates = [root] + [d for d in root.iterdir() if d.is_dir() and not d.name.endswith("_work")]
        for folder in candidates:
            if folder in seen:
                continue
            frames = list(folder.glob("*_f[0-9][0-9].dng"))
            if len(frames) >= 2:
                seen.add(folder)
                size_mb = sum(f.stat().st_size for f in frames) / 1e6
                found.append({
                    "path": str(folder), "name": folder.name, "frames": len(frames), "kind": "dng",
                    "mb": round(size_mb, 1), "where": label,
                })
        if len(found) >= 40:
            return found
    return found


def start_run(form):
    argv, out_dir, stem, sweep_rel = build_argv(form)

    def worker():
        state.update(
            running=True, cmd=shlex.join(argv), log=[], code=None,
            out=str(out_dir), stem=stem, sweep_rel=sweep_rel,
            started=time.time(), finished=None,
        )
        try:
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            proc = subprocess.Popen(
                argv, cwd=KIT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", env=env, bufsize=1,
            )
            for line in proc.stdout:
                state["log"].append(line)
                if len(state["log"]) > 4000:
                    state["log"] = state["log"][-2000:]
            state["code"] = proc.wait()
        except Exception as exc:
            state["log"].append(f"\n[gui] {exc}\n")
            state["code"] = 1
        finally:
            state["running"] = False
            state["finished"] = time.time()

    threading.Thread(target=worker, daemon=True).start()
    return shlex.join(argv)


def status_payload():
    started, finished = state.get("started"), state.get("finished")
    elapsed = int((finished or time.time()) - started) if started else 0
    files, exif_text, sweep_data, camera_info = [], "", None, None

    if state.get("code") == 0 and state.get("out"):
        sweep_rel = state.get("sweep_rel")
        if sweep_rel:
            report_p = Path(state["out"]) / sweep_rel / "sweep_report.json"
            if report_p.is_file():
                try:
                    raw = json.loads(report_p.read_text(encoding="utf-8"))
                    for it in raw.get("items") or []:
                        it["rel_path"] = f"{sweep_rel}/{it['file']}"
                    raw["folder"] = str(Path(state["out"]) / sweep_rel)
                    camera_info = raw.get("camera")
                    sweep_data = raw
                except Exception:
                    pass
        else:
            files = result_files(state["out"], state["stem"])
            report_data = read_report_data(state["out"], state["stem"])
            camera_info = report_data.get("camera")
            exif_text = read_jpg_exif(state["out"], state["stem"], report_data)

    return {
        "running": state["running"], "code": state["code"],
        "elapsed_s": elapsed, "log": "".join(state["log"]),
        "files": files, "exif": exif_text, "sweep": sweep_data,
        "camera": camera_info, "cmd": state["cmd"],
    }