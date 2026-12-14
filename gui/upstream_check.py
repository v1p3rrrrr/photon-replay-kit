"""Automated upstream drift, patch, model-asset, parser, and E2E checks for PhotonCamera."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.request

from . import KIT

WATCH_FILE = KIT / "patches" / "upstream_watch.json"
KNOWN_EXTERNAL_MODELS = {"flownet_flat.ncnn.param", "flownet_flat.ncnn.bin"}
MODEL_EXTENSIONS = (".param", ".bin", ".onnx", ".tflite", ".pt", ".mnn")


def load_watch():
    if WATCH_FILE.is_file():
        try:
            return json.loads(WATCH_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"baseline_sha": "", "files": {}}


def extract_cmake_asset_refs(cmake_texts):
    refs = set()
    pattern = re.compile(r"([\w.-]+\.(?:param|bin|onnx|tflite|pt|mnn))\b", re.I)
    for txt in cmake_texts:
        refs.update(pattern.findall(txt or ""))
    return refs


def index_tree_entries(entries):
    by_path = {}
    by_name = {}
    for entry in entries:
        p = entry["path"]
        sha = entry["sha"]
        by_path[p] = sha
        by_name.setdefault(Path(p).name, []).append((p, sha))
    return by_path, by_name


def inspect_tree_entries(entries, cmake_texts):
    """Compare upstream tree blob SHAs and model assets against kit baseline."""
    watch = load_watch()
    watched_files = watch.get("files") or {}
    by_path, by_name = index_tree_entries(entries)

    baseline_initialized = any(bool(meta.get("sha")) for meta in watched_files.values())
    changed = []
    missing_watched = []

    for key, meta in watched_files.items():
        if "/" in key:
            cur_sha = by_path.get(key)
            actual_path = key
        else:
            matches = by_name.get(key, [])
            actual_path, cur_sha = matches[0] if matches else (key, None)

        if cur_sha is None:
            missing_watched.append(key)
        elif baseline_initialized and meta.get("sha") and cur_sha != meta.get("sha"):
            changed.append({
                "path": actual_path,
                "reason": meta.get("reason", ""),
                "old_sha": meta["sha"][:8],
                "new_sha": cur_sha[:8],
            })

    cmake_refs = extract_cmake_asset_refs(cmake_texts)
    found_asset_models = {}
    for p in by_path:
        if p.startswith("app/src/main/assets/") and p.lower().endswith(MODEL_EXTENSIONS):
            found_asset_models[Path(p).name] = p

    missing_external = sorted(m for m in KNOWN_EXTERNAL_MODELS if m not in found_asset_models)
    unaccounted_models = sorted(
        p for name, p in found_asset_models.items()
        if name not in KNOWN_EXTERNAL_MODELS and name not in cmake_refs
    )

    warnings = []
    if not baseline_initialized:
        warnings.append("Эталон patches/upstream_watch.json ещё не заполнен (запустите: python -m gui.upstream_check --update-baseline)")
    for item in changed:
        warnings.append(f"Изменился {Path(item['path']).name} ({item['old_sha']} -> {item['new_sha']}): {item['reason']}")
    for m in missing_watched:
        warnings.append(f"В апстриме больше нет отслеживаемого файла: {m}")
    for m in missing_external:
        warnings.append(f"Не найдена внешняя модель в assets/: {m}")
    for p in unaccounted_models:
        warnings.append(f"Новая модель в assets/ не учтена в CMake/артефакте: {p}")

    return {
        "baseline_initialized": baseline_initialized,
        "baseline_sha": watch.get("baseline_sha", ""),
        "changed": changed,
        "missing_watched": missing_watched,
        "missing_external_models": missing_external,
        "unaccounted_models": unaccounted_models,
        "warnings": warnings,
    }


def git_tree_entries(photon_dir):
    res = subprocess.run(
        ["git", "-C", str(photon_dir), "ls-tree", "-r", "HEAD"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    entries = []
    for line in res.stdout.splitlines():
        if "\t" not in line:
            continue
        meta, path = line.split("\t", 1)
        parts = meta.split()
        if len(parts) >= 3 and parts[1] == "blob":
            entries.append({"path": path, "sha": parts[2]})
    return entries


def git_head_sha(photon_dir):
    return subprocess.run(
        ["git", "-C", str(photon_dir), "rev-parse", "HEAD"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.strip()


def update_baseline(photon_dir=None):
    if photon_dir:
        sha = git_head_sha(photon_dir)
        entries = git_tree_entries(photon_dir)
    else:
        head_req = urllib.request.Request(
            "https://api.github.com/repos/eszdman/PhotonCamera/commits/HEAD",
            headers={"User-Agent": "photon-replay-kit"},
        )
        with urllib.request.urlopen(head_req, timeout=15) as resp:
            sha = json.loads(resp.read().decode("utf-8"))["sha"]
        tree_req = urllib.request.Request(
            f"https://api.github.com/repos/eszdman/PhotonCamera/git/trees/{sha}?recursive=1",
            headers={"User-Agent": "photon-replay-kit"},
        )
        with urllib.request.urlopen(tree_req, timeout=15) as resp:
            entries = json.loads(resp.read().decode("utf-8"))["tree"]

    watch = load_watch()
    by_path, by_name = index_tree_entries(entries)
    watch["baseline_sha"] = sha
    for key, meta in (watch.get("files") or {}).items():
        if "/" in key:
            meta["sha"] = by_path.get(key, "")
        else:
            matches = by_name.get(key, [])
            meta["sha"] = matches[0][1] if matches else ""

    WATCH_FILE.write_text(json.dumps(watch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Updated {WATCH_FILE} to PhotonCamera {sha[:8]}")


def check_patches(photon_dir, patch_paths):
    ok = True
    lines = []
    for raw_p in patch_paths:
        p = Path(raw_p).resolve()
        if not p.is_file():
            lines.append(f"- ❌ Patch missing: `{raw_p}`")
            ok = False
            continue
        res = subprocess.run(
            ["git", "-C", str(photon_dir), "apply", "--check", str(p)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if res.returncode == 0:
            lines.append(f"- ✅ Patch applies cleanly: `{raw_p}`")
        else:
            ok = False
            touched = re.findall(r"^\+\+\+ b/(.+)$", p.read_text(encoding="utf-8", errors="ignore"), re.M)
            log_out = ""
            if touched:
                log_res = subprocess.run(
                    ["git", "-C", str(photon_dir), "log", "-n", "5", "--oneline", "--", *touched],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                log_out = log_res.stdout.strip()
            msg = f"- ❌ Patch FAILED: `{raw_p}`\n```\n{res.stderr.strip()}\n```"
            if log_out:
                msg += f"\nRecent upstream commits on patched files:\n```\n{log_out}\n```"
            lines.append(msg)
            print(msg, file=sys.stderr)
    return ok, lines


def append_summary(summary_file, title, md_lines):
    text = f"### {title}\n" + "\n".join(md_lines) + "\n\n"
    print(text)
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as fh:
            fh.write(text)


def run_e2e_matrix(photon_dir, build_dir, summary_file=None):
    from .schema import parse_tunables_from_cpp

    post_pp = Path(photon_dir) / "app" / "src" / "main" / "cpp" / "postpipeline" / "PostPipeline.cpp"
    esd_pp = Path(photon_dir) / "app" / "src" / "main" / "cpp" / "esd4d" / "ESD4D.cpp"
    post_fields = parse_tunables_from_cpp(post_pp.read_text(encoding="utf-8", errors="ignore"), "post") if post_pp.is_file() else []
    esd_fields = parse_tunables_from_cpp(esd_pp.read_text(encoding="utf-8", errors="ignore"), "esd4d") if esd_pp.is_file() else []

    def choices_for(fields, name, fallback):
        for f in fields:
            if f["name"] == name and f.get("choices"):
                return [c["value"] for c in f["choices"]]
        return fallback

    aligners = choices_for(esd_fields, "alignerSelect", ["halide", "flownet", "off"])
    denoisers = choices_for(post_fields, "denoiser", ["esd3d2", "kernel_v3", "kernel_network"])
    tones = choices_for(post_fields, "tonePipeline", ["curve", "new", "off"])

    cases = [("default+gainmap+sliders", ["--motion", "halide", "--gainmap", "--sharpness", "0.4", "--saturation", "1.2", "--contrast", "0.2", "--shadows", "0.1"])]
    for al in aligners:
        if al != "halide":
            cases.append((f"motion={al}", ["--motion", al]))
    for dn in denoisers:
        cases.append((f"denoiser={dn}", ["--motion", "off", "--pref", f"pref_tunable_postpipeline_denoiser={dn}"]))
    for tn in tones:
        if tn != "curve":
            cases.append((f"tone={tn}", ["--motion", "off", "--tone", tn]))

    utf8_env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    all_ok = True
    md = ["| Case | Status |", "|---|---|"]
    with tempfile.TemporaryDirectory() as tmp:
        tmp_p = Path(tmp)
        burst_zip = tmp_p / "e2e_burst.zip"
        subprocess.run(
            [sys.executable, str(KIT / "make_test_burst.py"), str(burst_zip), "--width", "320", "--height", "240", "--frames", "4"],
            env=utf8_env, check=True,
        )
        for label, extra in cases:
            out_dir = tmp_p / re.sub(r"[^a-zA-Z0-9_-]+", "_", label)
            cmd = [sys.executable, str(KIT / "replay_burst.py"), str(burst_zip), "-o", str(out_dir), "--build", str(build_dir), *extra]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=utf8_env)
            jpg = out_dir / "e2e_burst_replay.jpg"
            if res.returncode == 0 and jpg.is_file() and jpg.stat().st_size > 1000:
                md.append(f"| `{label}` | ✅ OK |")
            else:
                all_ok = False
                err = (res.stderr or res.stdout)[-800:].replace("\n", " ")
                md.append(f"| `{label}` | ❌ FAIL: `{err}` |")
                print(f"[E2E FAIL] {label}\n{res.stdout}\n{res.stderr}", file=sys.stderr)

    append_summary(summary_file, "E2E Matrix Test", md)
    return all_ok


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    p = argparse.ArgumentParser()
    p.add_argument("--photon-dir", type=Path, default=None)
    p.add_argument("--patch", action="append", default=[])
    p.add_argument("--audit", action="store_true")
    p.add_argument("--e2e", action="store_true")
    p.add_argument("--build", type=Path, default=KIT / "build" / "esd4d")
    p.add_argument("--summary-file", type=Path, default=None)
    p.add_argument("--update-baseline", action="store_true")
    a = p.parse_args()

    if a.update_baseline:
        update_baseline(a.photon_dir)
        return

    exit_code = 0
    if a.patch:
        if not a.photon_dir:
            sys.exit("--patch requires --photon-dir")
        ok, lines = check_patches(a.photon_dir, a.patch)
        append_summary(a.summary_file, "Patch Check", lines)
        if not ok:
            exit_code = 1

    if a.audit:
        if not a.photon_dir:
            sys.exit("--audit requires --photon-dir")
        from .schema import discover_from_local
        head = git_head_sha(a.photon_dir)
        schema = discover_from_local() or {}
        md = [f"PhotonCamera HEAD: `{head[:10]}`"]
        warnings = schema.get("warnings") or []
        if warnings:
            md.append("")
            for w in warnings:
                md.append(f"- ⚠️ {w}")
        else:
            md.append("- ✅ No watched file drift, unaccounted models, or parser gaps.")
        append_summary(a.summary_file, "Upstream Compatibility Audit", md)

    if a.e2e:
        if not a.photon_dir:
            sys.exit("--e2e requires --photon-dir")
        if not run_e2e_matrix(a.photon_dir, a.build, a.summary_file):
            exit_code = 1

    sys.exit(exit_code)


if __name__ == "__main__":
    main()