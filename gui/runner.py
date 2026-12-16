"""Burst scanning (.craw, .zip, DNG folders), paired JPG lookup, CLI execution, process stop, and history."""
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import signal
import string
import subprocess
import sys
import threading
import time
import zipfile

from . import KIT, UserError
from .schema import default_main_sliders, get_schema
from .sysinfo import get_sys_metrics

MAX_HISTORY_ITEMS = 25

state = {
    "running": False, "cmd": None, "log": [], "code": None,
    "out": None, "stem": None, "sweep_rel": None,
    "burst_path": None, "ref_jpg": None,
    "started": None, "finished": None,
    "active_proc": None, "stop_requested": False, "stopped": False,
    "hardware_warn": False,
}
lock = threading.Lock()
run_history = []
known_out_dirs = {(KIT / "out").resolve()}


def _jpg_candidates_map(directory):
    """Build {stem_lower: Path} for .jpg/.jpeg files in a directory."""
    mapping = {}
    try:
        for entry in directory.iterdir():
            if entry.is_file() and entry.suffix.lower() in (".jpg", ".jpeg"):
                key = entry.stem.lower()
                if key not in mapping or entry.suffix.lower() == ".jpg":
                    mapping[key] = entry
    except OSError:
        pass
    return mapping


def resolve_burst_target(burst_str):
    """Resolve user burst input (empty -> burst/, file or folder) identically to replay_burst.py."""
    raw = (burst_str or "").strip()
    if not raw:
        default_dir = KIT / "burst"
        if not default_dir.exists():
            return None
        burst_p = default_dir
    else:
        burst_p = Path(os.path.expanduser(raw))

    if not burst_p.exists():
        return None

    if burst_p.is_dir():
        dngs = sorted(burst_p.glob("*_f[0-9][0-9].dng"))
        if dngs:
            return burst_p
        zips = sorted(burst_p.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        if zips:
            return zips[0]
        craws = sorted(burst_p.glob("*.craw"), key=lambda p: p.stat().st_mtime, reverse=True)
        if craws:
            return craws[0]
        subdirs = sorted([d for d in burst_p.iterdir() if d.is_dir() and not d.name.endswith("_work")],
                         key=lambda p: p.stat().st_mtime, reverse=True)
        for d in subdirs:
            if list(d.glob("*_f[0-9][0-9].dng")):
                return d
    return burst_p


def find_paired_jpg(burst_str_or_path, cached_map=None):
    """Locate paired <stem>.jpg / <stem>.jpeg next to .craw/.zip or DNG folder, handling _burst suffix."""
    target = Path(burst_str_or_path) if isinstance(burst_str_or_path, Path) else resolve_burst_target(burst_str_or_path)
    if target is None or not target.exists():
        return None

    raw_stem = re.sub(r"\.(zip|craw)$", "", target.name, flags=re.I) if target.is_file() else target.name
    # Handle phone naming: archive is IMG_..._burst.zip while camera JPG is IMG_....jpg
    clean_stem = re.sub(r"([_-]burst|[_-]stack|[_-]raw|[_-]dng)$", "", raw_stem, flags=re.I)
    candidate_stems = [raw_stem]
    if clean_stem.lower() != raw_stem.lower():
        candidate_stems.append(clean_stem)
    else:
        candidate_stems.append(f"{raw_stem}_burst")

    parents = [target.parent] if target.is_file() else [target.parent, target]
    for parent in parents:
        fmap = cached_map if (cached_map is not None and parent == target.parent) else _jpg_candidates_map(parent)
        for s in candidate_stems:
            for ext in (".jpg", ".JPG", ".jpeg", ".JPEG"):
                cand = parent / f"{s}{ext}"
                if cand.is_file():
                    return cand.resolve()
            found = fmap.get(s.lower())
            if found:
                return found.resolve()
    return None


def build_argv(form):
    burst = (form.get("burst") or "").strip()
    if not burst:
        default_dir = KIT / "burst"
        if default_dir.exists():
            burst = str(default_dir)
        else:
            raise UserError("burst не выбран: выберите файл или положите кадры в папку burst/")
    burst = os.path.expanduser(burst)
    burst_p = Path(burst)
    if not burst_p.exists():
        raise UserError(f"не найден файл или папка: {burst}")

    out = (form.get("out") or "").strip() or "out"
    out_dir = (Path(out) if Path(out).is_absolute() else KIT / out).resolve()
    known_out_dirs.add(out_dir)

    argv = [sys.executable, "-u", str(KIT / "replay_burst.py"), str(burst_p), "-o", str(out_dir)]
    for flag, val in (("--motion", form.get("motion")), ("--tone", form.get("tone")),
                      ("--rotation", form.get("rotation")), ("--cfa", form.get("cfa"))):
        val = (val or "").strip()
        if val:
            argv += [flag, val]

    raw_timeout = form.get("step_timeout")
    if raw_timeout is not None and str(raw_timeout).strip() != "":
        try:
            t_val = float(raw_timeout)
            if t_val < 0:
                raise ValueError
        except ValueError:
            raise UserError("--step-timeout: ожидалось число >= 0")
        argv += ["--step-timeout", f"{t_val:g}"]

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

    resolved_target = resolve_burst_target(str(burst_p)) or burst_p
    stem = re.sub(r"\.(zip|craw)$", "", resolved_target.name, flags=re.I) if resolved_target.is_file() else resolved_target.name
    return argv, out_dir, stem, sweep_rel, resolved_target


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


def _summarize_changes(form):
    tags = []
    schema = get_schema(force_refresh=False)
    for spec in (schema.get("main_sliders") or default_main_sliders()):
        raw = form.get(spec["id"])
        if raw is None or str(raw).strip() == "":
            continue
        try:
            val = float(raw)
        except ValueError:
            continue
        if abs(val - float(spec["default"])) > 1e-6:
            tags.append(f"{spec['id']}={val:g}")

    for k, v in (form.get("esd4d_tunables") or {}).items():
        tags.append(f"{k}={v}")
    for k, v in (form.get("post_prefs") or {}).items():
        short_k = k.replace("pref_tunable_", "")
        tags.append(f"{short_k}={v}")

    if form.get("fixed_noise"):
        tags.append("fixed-noise")
    return tags


def _record_run_success(form, out_dir, stem, elapsed_s, burst_target):
    src_jpg = Path(out_dir) / f"{stem}_replay.jpg"
    if not src_jpg.is_file():
        return

    hist_dir = Path(out_dir) / "_history"
    hist_dir.mkdir(parents=True, exist_ok=True)
    seq = (run_history[0]["seq"] + 1) if run_history else 1
    stamp = datetime.now().strftime("%H%M%S")
    snap_name = f"run_{seq:03d}_{stamp}_{stem}.jpg"
    snap_path = (hist_dir / snap_name).resolve()
    shutil.copy2(src_jpg, snap_path)

    report_data = read_report_data(out_dir, stem)
    exif_text = read_jpg_exif(out_dir, stem, report_data)
    changes = _summarize_changes(form)
    ref_jpg = find_paired_jpg(burst_target)
    run_id = f"r{int(time.time() * 1000)}_{seq}"

    entry = {
        "id": run_id,
        "seq": seq,
        "stem": stem,
        "title": f"#{seq} · {stem}",
        "timestamp": datetime.now().strftime("%H:%M:%S"),
        "elapsed_s": elapsed_s,
        "out_dir": str(out_dir),
        "file": snap_name,
        "abs_path": str(snap_path),
        "burst_path": str(burst_target) if burst_target else "",
        "ref_jpg_name": ref_jpg.name if ref_jpg else None,
        "changes": changes,
        "exif": exif_text,
        "camera": report_data.get("camera"),
    }
    with lock:
        run_history.insert(0, entry)
        del run_history[MAX_HISTORY_ITEMS:]


def get_history():
    with lock:
        return [
            {k: v for k, v in item.items() if k != "abs_path"}
            for item in run_history
            if Path(item["abs_path"]).is_file()
        ]


def get_history_file(run_id):
    with lock:
        for item in run_history:
            if item["id"] == run_id:
                p = Path(item["abs_path"])
                return p if p.is_file() else None
    return None


def clear_history():
    with lock:
        run_history.clear()
    return {"ok": True}


def open_folder(raw_path):
    if not raw_path:
        raise UserError("путь к папке не указан")
    target = Path(raw_path).resolve()
    if not target.is_dir():
        raise UserError(f"папка не найдена: {raw_path}")

    allowed_roots = set(known_out_dirs)
    if state.get("out"):
        allowed_roots.add(Path(state["out"]).resolve())
    if not any(target == r or target.is_relative_to(r) for r in allowed_roots):
        raise UserError("открытие разрешено только для каталогов результатов")

    try:
        if os.name == "nt":
            os.startfile(str(target))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)], start_new_session=True)
        elif os.environ.get("WSL_DISTRO_NAME") or "microsoft" in platform.release().lower():
            win_path = subprocess.check_output(["wslpath", "-w", str(target)], text=True).strip()
            if shutil.which("explorer.exe"):
                subprocess.Popen(["explorer.exe", win_path], start_new_session=True)
            elif shutil.which("xdg-open"):
                subprocess.Popen(["xdg-open", str(target)], start_new_session=True)
            else:
                raise UserError("не найден explorer.exe или xdg-open")
        else:
            if not shutil.which("xdg-open"):
                raise UserError("утилита xdg-open не установлена")
            subprocess.Popen(["xdg-open", str(target)], start_new_session=True)
    except UserError:
        raise
    except Exception as exc:
        raise UserError(f"не удалось открыть папку: {exc}") from exc

    return {"ok": True, "path": str(target)}


def pick_native_path(kind="burst", initial_path=""):
    kind = "dir" if kind == "dir" else "burst"
    init_dir = KIT / "burst" if (KIT / "burst").is_dir() else KIT
    if initial_path:
        cand = Path(os.path.expanduser(initial_path))
        if not cand.is_absolute():
            cand = KIT / cand
        if cand.is_file():
            init_dir = cand.parent
        elif cand.is_dir():
            init_dir = cand
        elif cand.parent.is_dir():
            init_dir = cand.parent

    helper = r"""
import sys, tkinter as tk
from tkinter import filedialog
from pathlib import Path

kind, init_dir = sys.argv[1], sys.argv[2]
root = tk.Tk()
root.withdraw()
try:
    root.attributes("-topmost", True)
except Exception:
    pass
root.update()

if kind == "dir":
    res = filedialog.askdirectory(title="Select folder", initialdir=init_dir, parent=root)
else:
    res = filedialog.askopenfilename(
        title="Select burst (.craw, .zip or .dng inside folder)",
        initialdir=init_dir,
        filetypes=[
            ("PhotonCamera Bursts", "*.craw *.zip *.dng"),
            ("CRAW / ZIP archives", "*.craw *.zip"),
            ("DNG frames", "*.dng"),
            ("All files", "*.*"),
        ],
        parent=root,
    )
    if res and res.lower().endswith(".dng"):
        res = str(Path(res).parent)

root.destroy()
print(res or "", end="")
"""
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            [sys.executable, "-c", helper, kind, str(init_dir.resolve())],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=creation_flags, timeout=180,
        )
    except Exception as exc:
        raise UserError(f"не удалось открыть системный диалог: {exc}") from exc

    if proc.returncode != 0:
        err = (proc.stderr or "").strip()
        raise UserError(f"системный диалог недоступен: {err or 'ошибка tkinter'}")

    selected = proc.stdout.strip()
    if not selected:
        return {"ok": True, "cancelled": True, "path": ""}

    sel_p = Path(selected)
    ref_jpg = find_paired_jpg(sel_p) if kind == "burst" else None
    return {
        "ok": True,
        "cancelled": False,
        "path": str(sel_p),
        "name": sel_p.name,
        "ref_jpg_name": ref_jpg.name if ref_jpg else None,
    }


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
        jpg_map = _jpg_candidates_map(root)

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
                ref_jpg = find_paired_jpg(p, cached_map=jpg_map)
                found.append({
                    "path": str(p), "name": p.name, "frames": 0, "kind": "craw",
                    "mb": round(p.stat().st_size / 1e6, 1), "where": label,
                    "ref_jpg_name": ref_jpg.name if ref_jpg else None,
                })
            except OSError:
                continue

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
                ref_jpg = find_paired_jpg(p, cached_map=jpg_map)
                found.append({
                    "path": str(p), "name": p.name, "frames": frames, "kind": "zip",
                    "mb": round(p.stat().st_size / 1e6, 1), "where": label,
                    "ref_jpg_name": ref_jpg.name if ref_jpg else None,
                })
            except (OSError, zipfile.BadZipFile, KeyError):
                continue

        candidates = [root] + [d for d in root.iterdir() if d.is_dir() and not d.name.endswith("_work")]
        for folder in candidates:
            if folder in seen:
                continue
            frames = list(folder.glob("*_f[0-9][0-9].dng"))
            if len(frames) >= 2:
                seen.add(folder)
                size_mb = sum(f.stat().st_size for f in frames) / 1e6
                ref_jpg = find_paired_jpg(folder, cached_map=jpg_map if folder.parent == root else None)
                found.append({
                    "path": str(folder), "name": folder.name, "frames": len(frames), "kind": "dng",
                    "mb": round(size_mb, 1), "where": label,
                    "ref_jpg_name": ref_jpg.name if ref_jpg else None,
                })
        if len(found) >= 40:
            return found
    return found


def start_run(form):
    argv, out_dir, stem, sweep_rel, burst_target = build_argv(form)
    ref_jpg = find_paired_jpg(burst_target)

    def worker():
        t_start = time.time()
        state.update(
            running=True, cmd=shlex.join(argv), log=[], code=None,
            out=str(out_dir), stem=stem, sweep_rel=sweep_rel,
            burst_path=str(burst_target),
            ref_jpg=str(ref_jpg) if ref_jpg else None,
            started=t_start, finished=None,
            active_proc=None, stop_requested=False, stopped=False,
            hardware_warn=False,
        )
        try:
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            popen_kw = dict(
                cwd=KIT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", env=env, bufsize=1,
            )
            if os.name == "nt":
                popen_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            else:
                popen_kw["start_new_session"] = True

            proc = subprocess.Popen(argv, **popen_kw)
            state["active_proc"] = proc

            for line in proc.stdout:
                state["log"].append(line)
                if len(state["log"]) > 4000:
                    state["log"] = state["log"][-2000:]

            code = proc.wait()
            stopped = bool(state.get("stop_requested"))
            state["stopped"] = stopped
            if stopped:
                state["code"] = -1
            else:
                if code == 0 and not sweep_rel:
                    _record_run_success(form, out_dir, stem, int(time.time() - t_start), burst_target)
                # Detect timeout or Vulkan binary failure for telemetry highlight
                hw_warn = (code != 0)
                if sweep_rel and out_dir:
                    rep = Path(out_dir) / sweep_rel / "sweep_report.json"
                    if rep.is_file():
                        try:
                            rj = json.loads(rep.read_text(encoding="utf-8"))
                            if rj.get("had_errors") or rj.get("had_timeout"):
                                hw_warn = True
                        except Exception:
                            pass
                state["hardware_warn"] = hw_warn
                state["code"] = code
        except Exception as exc:
            state["log"].append(f"\n[gui] {exc}\n")
            state["code"] = 1
            state["hardware_warn"] = True
        finally:
            state["active_proc"] = None
            state["finished"] = time.time()
            state["running"] = False

    threading.Thread(target=worker, daemon=True).start()
    return shlex.join(argv)


def stop_run():
    with lock:
        proc = state.get("active_proc")
        running = state.get("running")
        if not running or proc is None:
            return {"ok": False, "error": "активный запуск не найден"}
        state["stop_requested"] = True
        state["log"].append("\n[gui] остановка процесса пользователем...\n")

    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    return {"ok": True}


def status_payload():
    started, finished = state.get("started"), state.get("finished")
    elapsed = int((finished or time.time()) - started) if started else 0
    files, exif_text, sweep_data, camera_info = [], "", None, None
    log_str = "".join(state["log"])

    progress = None
    if state.get("running") and state.get("sweep_rel"):
        matches = re.findall(r"\[(\d+/\d+)\]\s+running\s+", log_str)
        if matches:
            progress = matches[-1]

    if not state.get("running") and not state.get("stopped") and state.get("out"):
        sweep_rel = state.get("sweep_rel")
        if sweep_rel:
            report_p = Path(state["out"]) / sweep_rel / "sweep_report.json"
            if report_p.is_file():
                try:
                    raw = json.loads(report_p.read_text(encoding="utf-8"))
                    for it in raw.get("items") or []:
                        if it.get("file"):
                            it["rel_path"] = f"{sweep_rel}/{it['file']}"
                    raw["folder"] = str(Path(state["out"]) / sweep_rel)
                    camera_info = raw.get("camera")
                    sweep_data = raw
                except Exception:
                    pass
        elif state.get("code") == 0:
            files = result_files(state["out"], state["stem"])
            report_data = read_report_data(state["out"], state["stem"])
            camera_info = report_data.get("camera")
            exif_text = read_jpg_exif(state["out"], state["stem"], report_data)

    ref_jpg_path = state.get("ref_jpg")
    return {
        "running": state["running"],
        "stopped": bool(state.get("stopped")),
        "code": state["code"],
        "elapsed_s": elapsed,
        "progress": progress,
        "hardware_warn": bool(state.get("hardware_warn")),
        "log": log_str,
        "files": files,
        "out_dir": state.get("out"),
        "stem": state.get("stem"),
        "burst_path": state.get("burst_path"),
        "ref_jpg_name": Path(ref_jpg_path).name if ref_jpg_path else None,
        "exif": exif_text,
        "sweep": sweep_data,
        "camera": camera_info,
        "cmd": state["cmd"],
        "history": get_history(),
        "sys": get_sys_metrics(),
    }