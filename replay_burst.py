#!/usr/bin/env python3
"""Replay a PhotonCamera burst.zip through the full desktop pipeline.

Input : a burst archive saved by the camera app (DCIM/.../<name>.zip with
        <stem>_f00.dng ... <stem>_fNN.dng 16-bit raw frames).
Output: <stem>_replay.dng  - merged raw, white level 65535 (same format the
                             phone writes for stacked raws)
        <stem>_replay.jpg  - AMaZE demosaic + SmartNR + tone + sRGB
        <stem>_gain.png    - HDR gain map (with --gainmap)

Everything in between runs the real PhotonCamera native code:
    esd4d_burst  (Vulkan merge: noise estimate, alignment, KernelNet, combine)
    post_replay  (Vulkan post: demosaic, denoise, tone pipeline, sRGB)

Requires the binaries built by install_wsl.sh (default: ../build/esd4d).
Part of the PhotonCamera desktop replay kit. GPL-3.0.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import numpy as np
import tifffile

# Android SENSOR_INFO_COLOR_FILTER_ARRANGEMENT codes
CFA_CODES = {(0, 1, 1, 2): 0, (1, 0, 2, 1): 1, (1, 2, 0, 1): 2, (2, 1, 1, 0): 3}
CFA_NAMES = {0: "RGGB", 1: "GRBG", 2: "GBRG", 3: "BGGR"}


def fail(msg):
    sys.exit(f"error: {msg}")


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("burst", type=Path, help="burst.zip from the phone, or a folder with _fNN.dng frames")
    p.add_argument("-o", "--out", type=Path, default=Path("."), help="output directory (default: cwd)")
    p.add_argument("--motion", default="pyramid", choices=["off", "pyramid", "refineNet", "lk"],
                   help="alignment method (default: pyramid; 'halide' needs a Halide build)")
    p.add_argument("--merge-strength", type=float, default=None, metavar="STOPS",
                   help="merge strength in stops (camera default -0.5)")
    p.add_argument("--tunables", type=Path, metavar="FILE",
                   help="key=value overrides for esd4d Tunables.hpp fields")
    p.add_argument("--fixed-noise", action="store_true",
                   help="disable the adaptive noise estimator, trust the EXIF model")
    p.add_argument("--noise", nargs=2, type=float, metavar=("S", "O"),
                   help="override the noise model (raw DN units, single frame)")
    p.add_argument("--noise-profile-occurrence", type=int, default=None, metavar="N",
                   help="select among duplicate NoiseProfile tags (0=first)")
    p.add_argument("--tone", default=None, choices=["curve", "new", "off"], help="tone pipeline for the JPG")
    p.add_argument("--rotation", type=int, default=None, choices=[0, 90, 180, 270], help="output rotation")
    p.add_argument("--cfa", type=int, default=None, choices=[0, 1, 2, 3], help="override the CFA pattern")
    p.add_argument("--gainmap", action="store_true", help="also render the HDR gain map")
    p.add_argument("--keep-intermediate", action="store_true", help="keep the unpacked frames and manifest")
    p.add_argument("--esd4d", type=Path, default=None, help="path to esd4d_burst")
    p.add_argument("--post", type=Path, default=None, help="path to post_replay")
    p.add_argument("--build", type=Path, default=Path(__file__).resolve().parent / "build" / "esd4d",
                   help="build directory holding esd4d_burst and postpipeline/post_replay")
    return p.parse_args()


def resolve_binary(path):
    """Native Windows builds are .exe; fall back to that suffix if needed."""
    if path.is_file():
        return path
    exe = path.with_suffix(".exe")
    return exe if exe.is_file() else path


def find_binaries(args):
    esd = (args.esd4d or args.build / "esd4d_burst").resolve()
    post = (args.post or args.build / "postpipeline" / "post_replay").resolve()
    esd, post = resolve_binary(esd), resolve_binary(post)
    for b in (esd, post):
        if not b.is_file():
            fail(f"binary not found: {b}\nbuild locally (install_wsl.sh) or unpack a GitHub Actions "
                 f"artifact and pass --build/--esd4d/--post")
    return esd, post


def unpack_burst(burst, workdir):
    if burst.is_dir():
        frames = sorted(burst.glob("*_f[0-9][0-9].dng"))
        if not frames:
            fail(f"no _fNN.dng frames in {burst}")
        return frames
    if not burst.is_file():
        fail(f"burst archive not found: {burst}")
    with zipfile.ZipFile(burst) as zf:
        names = sorted(n for n in zf.namelist() if re.search(r"_f\d\d\.dng$", n, re.I))
        if len(names) < 2:
            fail(f"{burst.name}: expected at least two _fNN.dng entries")
        zf.extractall(workdir)
    return [workdir / n for n in names]


def tag_values(page, code):
    """All occurrences of a tag (handles duplicate NoiseProfile tags)."""
    return [t.value for t in page.tags.getall(code, [])]


def as_black_levels(value):
    vals = [float(v) for v in (value if isinstance(value, (list, tuple)) else [value])]
    return (vals * 4)[:4] if len(vals) == 1 else vals


def read_frame(path, occurrence):
    with tifffile.TiffFile(path) as tf:
        page = tf.pages[0]
        raw = tf.asarray()
        if raw.ndim != 2 or raw.dtype != np.uint16:
            fail(f"{path.name}: expected a 16-bit single-plane CFA image")
        black = as_black_levels(tag_values(page, 50714)[0]) if tag_values(page, 50714) else [0.0] * 4
        white = tag_values(page, 50717)
        white = float(white[0]) if white else 65535.0
        cfa = tag_values(page, 33422)
        cfa_code = CFA_CODES.get(tuple(cfa[0])) if cfa else None
        iso = tag_values(page, 34855)
        iso = int(iso[0]) if iso else 100
        profiles = tag_values(page, 51041)
        description = tag_values(page, 270)
        description = description[0] if description else ""
    if len(profiles) > 1 and occurrence is None:
        fail(f"{path.name}: {len(profiles)} NoiseProfile tags; pass --noise-profile-occurrence "
             f"(0 or 1). Using the wrong one skews denoising by orders of magnitude.")
    if profiles:
        prof = profiles[occurrence or 0]
        pairs = [float(x) for x in prof]
        if len(pairs) == 2:
            pairs *= 3
        noise = (sum(pairs[0::2]) / 3.0, sum(pairs[1::2]) / 3.0)  # R/G/B average, single frame
    else:
        noise = None
    layer = re.search(r"layerMpy=([\d.]+)", description)
    return dict(path=path, raw=raw, black=black, white=white, cfa=cfa_code, iso=iso,
                noise=noise, layer=float(layer.group(1)) if layer else 1.0)


def run(cmd, **kw):
    t0 = time.time()
    # errors=replace: the Windows console codepage may mangle tool output.
    proc = subprocess.run([str(c) for c in cmd], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)
    dt = (time.time() - t0) * 1000
    if proc.returncode:
        sys.stderr.write(proc.stderr[-4000:])
        fail(f"command failed ({dt:.0f} ms): {' '.join(str(c) for c in cmd)}")
    return proc, dt


def rgba_to_png(data, width, height, path):
    from PIL import Image
    plane = np.frombuffer(data, np.uint8)
    if plane.size == width * height * 4:
        shape = (height, width)
    else:  # rotated 90/270 output
        shape = (width, height)
    image = Image.frombytes("RGBA", shape[::-1], plane.tobytes())
    if path.suffix.lower() in (".jpg", ".jpeg"):
        image = image.convert("RGB")
    image.save(path)


def write_dng(output, pixels_u16, reference, description):
    """Merged raw in the phone's stacked-DNG format: white 65535, black 0."""
    with tifffile.TiffFile(reference) as tf:
        source = {t.code: t for t in tf.pages[0].tags.values()}
        tags = {code: (int(t.dtype), t.count, t.value) for code, t in source.items()}
        # Layout, strip and provenance tags are regenerated; the single-frame
        # noise profile no longer describes the merged image.
        for code in [254, 256, 257, 258, 259, 262, 270, 273, 277, 278, 279, 282, 283, 284,
                     296, 305, 330, 34665, 34853, 51041, 33434, 33437, 34855, 36864, 36867,
                     36868, 37386]:
            tags.pop(code, None)
        tags[50706] = (1, 4, b"\x01\x04\x00\x00")  # DNGVersion
        tags[50707] = (1, 4, b"\x01\x03\x00\x00")  # DNGBackwardVersion
        tags[50714] = (3, 4, (0, 0, 0, 0))         # BlackLevel
        tags[50717] = (4, 1, 65535)                # WhiteLevel (FAKE_WL)
        extras = [(code, *item, False) for code, item in sorted(tags.items())]
        tifffile.imwrite(output, pixels_u16, photometric=32803, metadata=None, software="photon-replay-kit",
                         description=description, compression=None, rowsperstrip=pixels_u16.shape[0],
                         extratags=extras)


def main():
    args = parse_args()
    esd, post = find_binaries(args)
    args.out.mkdir(parents=True, exist_ok=True)
    stem = args.burst.name.rsplit(".zip", 1)[0] if args.burst.is_file() else args.burst.name
    workdir = args.out / f"{stem}_work"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir()
    cache = workdir / "pipeline-cache"

    frames = [read_frame(p, args.noise_profile_occurrence) for p in unpack_burst(args.burst, workdir)]
    ref = frames[0]
    h, w = ref["raw"].shape
    for f in frames:
        if f["raw"].shape != (h, w):
            fail(f"{f['path'].name}: frame size differs from the reference")
    cfa = args.cfa if args.cfa is not None else ref["cfa"]
    if cfa is None:
        fail("CFAPattern tag missing; pass --cfa 0..3 (0=RGGB 1=GRBG 2=GBRG 3=BGGR)")
    noise_s, noise_o = args.noise if args.noise else ref["noise"] or (0.0, 0.0)

    print(f"burst   : {len(frames)} frames, {w}x{h}, CFA {CFA_NAMES[cfa]}, "
          f"white {ref['white']:.0f}, black {min(ref['black']):.1f}..{max(ref['black']):.1f}")
    print(f"noise   : S={noise_s:.6g} O={noise_o:.6g} (single-frame, raw DN; "
          f"{'overridden' if args.noise else 'from EXIF NoiseProfile'})")

    manifest = [f"{w} {h} {cfa} {ref['white']:.0f} {ref['black'][0]:.4g} {ref['black'][1]:.4g} "
                f"{ref['black'][2]:.4g} {ref['black'][3]:.4g} {noise_s:.9g} {noise_o:.9g} {args.motion}"]
    for f in frames:
        name = f["path"].name
        plane = workdir / (name.replace(".dng", ".u16"))
        plane.write_bytes(np.ascontiguousarray(f["raw"], dtype="<u2").tobytes())
        manifest.append(f'"{plane.name}" u16 {f["layer"]:.6g} {f["iso"]}')
    (workdir / "manifest.txt").write_text("\n".join(manifest) + "\n")

    merge_cmd = [esd, "manifest.txt", "merged.f16", "--pipeline-cache", cache]
    if args.merge_strength is not None:
        merge_cmd += ["--merge-strength", f"{args.merge_strength}"]
    if args.tunables:
        merge_cmd += ["--tunables", args.tunables.resolve()]
    if args.fixed_noise or args.noise:
        merge_cmd += ["--fixed-noise"]
    proc, merge_ms = run(merge_cmd, cwd=workdir)
    noise_line = re.search(r"Noise S=\S+ O=\S+", proc.stdout)
    applied = dict(re.findall(r"(\w+)=(\S+)", noise_line.group(0))) if noise_line else {}
    print(f"esd4d   : merged in {merge_ms:.0f} ms; applied noise "
          f"{noise_line.group(0) if noise_line else 'not reported'}")

    merged = np.fromfile(workdir / "merged.f16", dtype="<f2")
    if merged.size != w * h:
        fail(f"merged.f16 has {merged.size} samples, expected {w * h}")
    m32 = merged.astype(np.float32)
    print(f"merged  : range [{m32.min():.4f}, {m32.max():.4f}], mean {m32.mean():.4f}")

    # Post expects the stacking noise model (single frame / frame count), raw DN.
    post_s, post_o = (args.noise if args.noise else (noise_s / len(frames), noise_o / len(frames)))
    post_cmd = [post, "sdr", w, h, 16, "merged.f16", "out.rgba8", f"{post_s:.9g}", f"{post_o:.9g}",
                "--cfa", cfa, "--pipeline-cache", cache]
    if args.tone:
        post_cmd += ["--tone", args.tone]
    if args.rotation is not None:
        post_cmd += ["--rotation", args.rotation]
    proc, post_ms = run(post_cmd, cwd=workdir)
    print(f"post    : {proc.stdout.strip()}")

    dng_path = args.out / f"{stem}_replay.dng"
    jpg_path = args.out / f"{stem}_replay.jpg"
    write_dng(dng_path, np.rint(np.clip(m32, 0, 1) * 65535).astype("<u2").reshape(h, w),
              ref["path"], f"PhotonCamera desktop replay; {len(frames)} frames; motion={args.motion}")
    rgba_to_png((workdir / "out.rgba8").read_bytes(), w, h, jpg_path)

    if args.gainmap:
        gain_cmd = [post, "gainmap", w, h, 16, "merged.f16", "gain.rgba8", f"{post_s:.9g}",
                    f"{post_o:.9g}", "--cfa", cfa, "--pipeline-cache", cache]
        if args.tone:
            gain_cmd += ["--tone", args.tone]
        if args.rotation is not None:
            gain_cmd += ["--rotation", args.rotation]
        run(gain_cmd, cwd=workdir)
        rgba_to_png((workdir / "gain.rgba8").read_bytes(), w, h, args.out / f"{stem}_gain.png")

    summary = dict(frames=len(frames), width=w, height=h, cfa=CFA_NAMES[cfa], motion=args.motion,
                   merge_ms=round(merge_ms), post_ms=round(post_ms),
                   noise=dict(source="override" if args.noise else "exif", s=noise_s, o=noise_o),
                   post_noise=dict(s=post_s, o=post_o),
                   applied_noise={k: float(v) for k, v in applied.items()},
                   merge_strength=args.merge_strength, tunables=str(args.tunables) if args.tunables else None)
    (args.out / f"{stem}_report.json").write_text(json.dumps(summary, indent=2))

    if not args.keep_intermediate:
        shutil.rmtree(workdir)
    print(f"output  : {dng_path.name}, {jpg_path.name}"
          + (f", {stem}_gain.png" if args.gainmap else "")
          + f", {stem}_report.json")


if __name__ == "__main__":
    main()
