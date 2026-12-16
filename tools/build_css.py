#!/usr/bin/env python3
"""Download Tailwind CSS v4 Standalone CLI + DaisyUI v5 locally into .css-tools/ and build gui/static/app.css."""
import argparse
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / ".css-tools"
INPUT_CSS = ROOT / "tools" / "css" / "input.css"
OUTPUT_CSS = ROOT / "gui" / "static" / "app.css"

DAISY_ASSETS = {
    "daisyui.mjs": "https://github.com/saadeghi/daisyui/releases/latest/download/daisyui.mjs",
    "daisyui-theme.mjs": "https://github.com/saadeghi/daisyui/releases/latest/download/daisyui-theme.mjs",
}


def tailwind_binary_info():
    sys_name = platform.system()
    arch = platform.machine().lower()
    is_arm = arch in ("aarch64", "arm64")
    is_x64 = arch in ("x86_64", "amd64")

    if sys_name == "Windows" and is_x64:
        return "tailwindcss.exe", "https://github.com/tailwindlabs/tailwindcss/releases/latest/download/tailwindcss-windows-x64.exe"
    if sys_name == "Linux" and is_x64:
        return "tailwindcss", "https://github.com/tailwindlabs/tailwindcss/releases/latest/download/tailwindcss-linux-x64"
    if sys_name == "Linux" and is_arm:
        return "tailwindcss", "https://github.com/tailwindlabs/tailwindcss/releases/latest/download/tailwindcss-linux-arm64"
    if sys_name == "Darwin" and is_arm:
        return "tailwindcss", "https://github.com/tailwindlabs/tailwindcss/releases/latest/download/tailwindcss-macos-arm64"
    if sys_name == "Darwin" and is_x64:
        return "tailwindcss", "https://github.com/tailwindlabs/tailwindcss/releases/latest/download/tailwindcss-macos-x64"
    raise RuntimeError(f"Unsupported platform for Tailwind Standalone CLI: {sys_name} {arch}")


def download_file(url, dest, executable=False):
    print(f"Downloading {dest.name} from {url} ...")
    req = urllib.request.Request(url, headers={"User-Agent": "photon-replay-kit"})
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as fh:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            fh.write(chunk)
    tmp.replace(dest)
    if executable and os.name != "nt":
        dest.chmod(dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def ensure_tools(force_update=False):
    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    cli_name, cli_url = tailwind_binary_info()
    cli_path = TOOLS_DIR / cli_name

    if force_update or not cli_path.is_file() or cli_path.stat().st_size == 0:
        download_file(cli_url, cli_path, executable=True)

    for fname, url in DAISY_ASSETS.items():
        fpath = TOOLS_DIR / fname
        if force_update or not fpath.is_file() or fpath.stat().st_size == 0:
            download_file(url, fpath, executable=False)

    return cli_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true", help="watch gui/static and rebuild automatically")
    parser.add_argument("--update", action="store_true", help="re-download Tailwind CLI and DaisyUI bundles")
    args = parser.parse_args()

    if not INPUT_CSS.is_file():
        sys.exit(f"Missing input CSS: {INPUT_CSS}")

    cli_path = ensure_tools(force_update=args.update)
    OUTPUT_CSS.parent.mkdir(parents=True, exist_ok=True)

    cmd = [str(cli_path), "-i", str(INPUT_CSS), "-o", str(OUTPUT_CSS)]
    cmd.append("--watch" if args.watch else "--minify")
    print("Running:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        sys.exit(res.returncode)
    if not args.watch and OUTPUT_CSS.is_file():
        kb = OUTPUT_CSS.stat().st_size / 1024.0
        print(f"OK: built {OUTPUT_CSS.relative_to(ROOT)} ({kb:.1f} KB)")


if __name__ == "__main__":
    main()