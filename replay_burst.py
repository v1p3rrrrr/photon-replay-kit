#!/usr/bin/env python3
"""Replay a PhotonCamera burst through the full native desktop pipeline.

Input : a burst archive saved by the camera app (DCIM/.../<name>.zip with
        <stem>_f00.dng ... <stem>_fNN.dng 16-bit raw frames) or a folder.
Output: <stem>_replay.dng  - merged raw, white level 65535 (same format the
                             phone writes for stacked raws)
        <stem>_replay.jpg  - AMaZE demosaic + SmartNR + tone + sRGB
        <stem>_gain.png    - HDR gain map (with --gainmap)

Everything in between runs the real PhotonCamera native code:
    esd4d_burst  (Vulkan merge: noise estimate, alignment, KernelNet, combine)
    post_replay  (Vulkan post: demosaic, denoise, tone pipeline, sRGB)

Part of the PhotonCamera desktop replay kit. GPL-3.0.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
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
    default_burst = Path(__file__).resolve().parent / "burst"
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("burst", nargs="?", type=Path, default=default_burst,
                   help=f"burst.zip from the phone, or a folder with _fNN.dng frames (default: {default_burst.name})")
    p.add_argument("-o", "--out", type=Path, default=Path("."), help="output directory (default: cwd)")
    p.add_argument("--motion", default="halide", choices=["halide", "flownet", "off"],
                   help="alignment method (default: halide)")
    p.add_argument("--merge-strength", type=float, default=None, metavar="STOPS",
                   help="merge strength in stops (camera default 0, range -4..+8)")
    p.add_argument("--denoise-strength", type=float, default=0.0, metavar="STOPS",
                   help="post denoise strength in stops (camera default 0, range -6..+4)")
    p.add_argument("--sharpness", type=float, default=None, metavar="VAL",
                   help="main sharpness slider (camera default 0.20, range -0.2..+1.0)")
    p.add_argument("--saturation", type=float, default=None, metavar="VAL",
                   help="main saturation slider (camera default 1.0, range 0..3)")
    p.add_argument("--contrast", type=float, default=None, metavar="VAL",
                   help="main contrast slider (camera default 0.0, range 0..3)")
    p.add_argument("--shadows", type=float, default=None, metavar="VAL",
                   help="main shadows slider (camera default 0.0, range -1..+2)")
    p.add_argument("--tunables", type=Path, metavar="FILE",
                   help="key=value overrides for esd4d Tunables.hpp fields")
    p.add_argument("--fixed-noise", action="store_true",
                   help="disable the adaptive noise estimator, trust the EXIF model")
    p.add_argument("--noise", nargs=2, type=float, metavar=("S", "O"),
                   help="override the noise model (raw DN units, single frame)")
    p.add_argument("--noise-profile-occurrence", type=int, default=None, metavar="N",
                   help="select among duplicate NoiseProfile tags (0 or 1)")
    p.add_argument("--tone", default=None, choices=["curve", "new", "off"],
                   help="tone pipeline for the JPG (default: camera default 'curve')")
    p.add_argument("--rotation", type=int, default=None, choices=[0, 90, 180, 270], help="output rotation")
    p.add_argument("--cfa", type=int, default=None, choices=[0, 1, 2, 3],
                   help="override CFA pattern (0=RGGB, 1=GRBG, 2=GBRG, 3=BGGR; default: from EXIF)")
    p.add_argument("--white", type=str, default=None,
                   help="override white point (AsShotNeutral) as r,g,b")
    p.add_argument("--matrix", type=str, default=None,
                   help="override 3x3 color matrix (Camera->sRGB) as 9 comma-separated floats")
    p.add_argument("--pref", action="append", default=[], metavar="KEY=VALUE",
                   help="override a post_replay tunable preference (repeatable)")
    p.add_argument("--gainmap", action="store_true", help="also render the HDR gain map")
    p.add_argument("--keep-intermediate", action="store_true", help="keep unpacked frames and manifest")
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

def find_flownet_models(esd_bin):
    kit_root = Path(__file__).resolve().parent
    for folder in (esd_bin.parent, kit_root / "PhotonCamera" / "app" / "src" / "main" / "assets" / "models"):
        param = folder / "flownet_flat.ncnn.param"
        weights = folder / "flownet_flat.ncnn.bin"
        if param.is_file() and weights.is_file():
            return param.resolve(), weights.resolve()
    fail(f"FlowNet models (flownet_flat.ncnn.param/.bin) not found in {esd_bin.parent}")

def find_binaries(args):
    esd = (args.esd4d or args.build / "esd4d_burst").resolve()
    post = (args.post or args.build / "postpipeline" / "post_replay").resolve()
    esd, post = resolve_binary(esd), resolve_binary(post)
    for b in (esd, post):
        if not b.is_file():
            fail(f"binary not found: {b}\nbuild locally or pass --build/--esd4d/--post")
    return esd, post


def unpack_burst(burst, workdir):
    if burst.is_dir():
        frames = sorted(burst.glob("*_f[0-9][0-9].dng"))
        if not frames:
            zips = sorted(burst.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
            if zips:
                return unpack_burst(zips[0], workdir)
            subdirs = sorted([d for d in burst.iterdir() if d.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True)
            for d in subdirs:
                frames = sorted(d.glob("*_f[0-9][0-9].dng"))
                if frames:
                    return frames
            fail(f"no _fNN.dng frames found in {burst}")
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


def parse_rationals(val):
    if isinstance(val, (tuple, list)) and len(val) > 0 and isinstance(val[0], (tuple, list)):
        return [float(a) / float(b) for a, b in val]
    return [val[i * 2] / val[i * 2 + 1] for i in range(len(val) // 2)]


def parse_neutral(page):
    tag = page.tags.get(50728)  # AsShotNeutral
    if not tag:
        return None
    floats = parse_rationals(tag.value)
    if len(floats) == 4:
        r, g, b = floats[0], (floats[1] + floats[2]) * 0.5, floats[3]
    elif len(floats) >= 3:
        r, g, b = floats[0], floats[1], floats[2]
    else:
        return None
    if g <= 0:
        return None
    return np.array([r / g, 1.0, b / g], dtype=np.float64)


def compute_color_matrix(page, neutral):
    """Compute Camera_unbalanced -> sRGB matrix with baked-in AsShotNeutral (Bradford)."""
    cmatrix_tag = page.tags.get(50721)  # ColorMatrix1
    if not cmatrix_tag:
        return None
    cm1_vals = parse_rationals(cmatrix_tag.value)
    if len(cm1_vals) < 9:
        return None
    cm1 = np.array(cm1_vals[:9], dtype=np.float64).reshape(3, 3)

    calib_tag = page.tags.get(50723)  # CameraCalibration1
    if calib_tag:
        cc1_vals = parse_rationals(calib_tag.value)
        if len(cc1_vals) >= 9:
            cm1 = np.array(cc1_vals[:9], dtype=np.float64).reshape(3, 3) @ cm1

    try:
        inv_cm1 = np.linalg.inv(cm1)
    except np.linalg.LinAlgError:
        return None

    XYZ_D65 = np.array([0.95047, 1.00000, 1.08883])
    XYZ_TO_sRGB = np.array([
        [ 3.2404542, -1.5371385, -0.4985314],
        [-0.9692660,  1.8760108,  0.0415560],
        [ 0.0556434, -0.2040259,  1.0572252]
    ])
    BRADFORD = np.array([
        [ 0.8951000,  0.2664000, -0.1614000],
        [-0.7502000,  1.7135000,  0.0367000],
        [ 0.0389000, -0.0685000,  1.0296000]
    ])

    if neutral is not None and np.all(neutral > 0):
        xyz_src = inv_cm1 @ neutral
        adapt = np.linalg.inv(BRADFORD) @ np.diag((BRADFORD @ XYZ_D65) / (BRADFORD @ xyz_src)) @ BRADFORD
        m_total = XYZ_TO_sRGB @ adapt @ inv_cm1
    else:
        m_total = XYZ_TO_sRGB @ inv_cm1

    return ",".join(f"{x:.6f}" for x in m_total.flatten())


def read_frame(path, occurrence):
    with tifffile.TiffFile(path) as tf:
        page = tf.pages[0]
        raw = tf.asarray()
        if raw.ndim != 2 or raw.dtype != np.uint16:
            fail(f"{path.name}: expected a 16-bit single-plane CFA image")

        black = as_black_levels(tag_values(page, 50714)[0]) if tag_values(page, 50714) else [0.0] * 4

        white_tag = tag_values(page, 50717)
        if white_tag:
            w_val = white_tag[0]
            white = float(w_val[0] if isinstance(w_val, (list, tuple)) else w_val)
        else:
            white = 65535.0

        cfa = tag_values(page, 33422)
        cfa_code = CFA_CODES.get(tuple(cfa[0])) if cfa else None

        iso_tag = tag_values(page, 34855)
        if iso_tag:
            i_val = iso_tag[0]
            iso = int(i_val[0] if isinstance(i_val, (list, tuple)) else i_val)
        else:
            iso = 100

        profiles = tag_values(page, 51041)
        description = tag_values(page, 270)
        description = description[0] if description else ""

    if profiles:
        if len(profiles) > 1:
            if occurrence is not None:
                prof_idx = occurrence
            else:
                prof_idx = max(range(len(profiles)), key=lambda i: float(profiles[i][0]))
                if "_f00" in path.name:
                    print(f"[{path.name}] Обнаружено {len(profiles)} тега NoiseProfile:")
                    for idx, p in enumerate(profiles):
                        pairs = [float(x) for x in p]
                        marker = " <== выбран по умолчанию" if idx == prof_idx else ""
                        print(f"  [индекс {idx}]: S={pairs[0]:.4g}, O={pairs[1]:.4g} -> {pairs[:6]}{marker}")
                    print("  (можно переопределить через --noise-profile-occurrence <0 или 1>)\n")
            prof = profiles[prof_idx]
        else:
            prof = profiles[0]

        pairs = [float(x) for x in prof]
        if len(pairs) == 2:
            pairs *= 3
        noise = (sum(pairs[0::2]) / 3.0, sum(pairs[1::2]) / 3.0)
    else:
        noise = None

    layer = re.search(r"layerMpy=([\d.]+)", description)
    return dict(path=path, raw=raw, black=black, white=white, cfa=cfa_code, iso=iso,
                noise=noise, layer=float(layer.group(1)) if layer else 1.0)


def run(cmd, **kw):
    t0 = time.time()
    proc = subprocess.run([str(c) for c in cmd], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)
    dt = (time.time() - t0) * 1000
    if proc.returncode:
        err_msg = proc.stderr.strip() or proc.stdout.strip()
        sys.stderr.write(proc.stderr[-4000:])
        fail(f"command failed ({dt:.0f} ms): {' '.join(str(c) for c in cmd)}\n[STDERR]: {err_msg}")
    return proc, dt


def rgba_to_png(data, width, height, path, rotation=0, exif_description=None):
    from PIL import Image
    plane = np.frombuffer(data, np.uint8)
    out_w, out_h = (height, width) if rotation in (90, 270) else (width, height)
    image = Image.frombytes("RGBA", (out_w, out_h), plane.tobytes())
    if path.suffix.lower() in (".jpg", ".jpeg"):
        image = image.convert("RGB")
        if exif_description:
            exif = Image.Exif()
            # EXIF ImageDescription (270) по стандарту TIFF/EXIF хранит ASCII
            exif[270] = exif_description.encode("ascii", "replace").decode("ascii")
            exif[305] = "photon-replay-kit"
            image.save(path, quality=95, exif=exif.tobytes())
            return
    image.save(path, quality=95)

def build_exif_description(args, frames_count, cfa, base_s, base_o, post_s, post_o, merge_ms, post_ms):
    """Формирует EXIF ImageDescription в формате Parameters.describe() из PhotonCamera."""
    sharp = args.sharpness if args.sharpness is not None else 0.20
    sat = args.saturation if args.saturation is not None else 1.00
    contrast = args.contrast if args.contrast is not None else 0.00
    shadows = args.shadows if args.shadows is not None else 0.00
    denoise_str = args.denoise_strength if args.denoise_strength is not None else 0.00
    merge_str = args.merge_strength if args.merge_strength is not None else 0.00

    lines = [
        "parameters:",
        f" hasGainMap={bool(args.gainmap)}",
        f" FrameCount={frames_count}",
        f" CFA={CFA_NAMES[cfa]} ({cfa})",
        f" Motion={args.motion}",
        f" Sharp={sharp:.2f}",
        f" Sat={sat:.2f}",
        f" Contrast={contrast:.2f}",
        f" Denoise={denoise_str:.2f}",
        f" Noise Merging={merge_str:.2f}",
        f" Shadows={shadows:.2f}",
        f" FixedNoise={bool(args.fixed_noise or args.noise)}",
        f" AppliedNoiseS={base_s:.6g}",
        f" AppliedNoiseO={base_o:.6g}",
        f" PostNoiseS={post_s:.6g}",
        f" PostNoiseO={post_o:.6g}",
        f" TotalProcessingTime={round(merge_ms + post_ms)}ms",
        f" MergeTime={round(merge_ms)}ms",
        f" PostProcessingTime={round(post_ms)}ms",
    ]

    tunable_lines = []
    if args.tunables and args.tunables.is_file():
        for raw_line in args.tunables.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = raw_line.strip()
            if s and not s.startswith("#"):
                tunable_lines.append(f" [ESD4D] {s}")
    if args.tone:
        tunable_lines.append(f" [POST] pref_tunable_postpipeline_tonepipeline={args.tone}")
    for pref in args.pref:
        tunable_lines.append(f" [POST] {pref}")

    if tunable_lines:
        lines.append("tunables:")
        lines.extend(tunable_lines)

    return "\n".join(lines)


def write_dng(output, pixels_u16, reference, description):
    """Merged raw in standard DNG format: white 65535, black 0."""
    with tifffile.TiffFile(reference) as tf:
        page = tf.pages[0]
        source = {t.code: t for t in page.tags.values()}

        for code in [254, 256, 257, 258, 259, 262, 270, 273, 277, 278, 279, 282, 283, 284,
                     296, 305, 330, 34665, 34853, 51041, 33434, 33437, 34855, 36864, 36867,
                     36868, 37386]:
            source.pop(code, None)

        extras = [
            (254, 4, 1, 0, False),                       # NewSubFileType = 0 (full-res raw)
            (50706, 1, 4, b"\x01\x04\x00\x00", False),   # DNGVersion 1.4
            (50707, 1, 4, b"\x01\x03\x00\x00", False),   # DNGBackwardVersion 1.3
            (50714, 4, 4, (0, 0, 0, 0), False),          # BlackLevel: 0
            (50717, 4, 1, 65535, False),                 # WhiteLevel: 65535
        ]

        for code, t in source.items():
            if code in (50706, 50707, 50714, 50717):
                continue
            val = t.value
            dtype = int(t.dtype)
            count = t.count

            if dtype in (5, 10) and isinstance(val, (tuple, list)):
                if len(val) == count * 2:
                    val = tuple((val[i * 2], val[i * 2 + 1]) for i in range(count))

            extras.append((code, dtype, count, val, False))

        extras.sort(key=lambda x: x[0])
        tifffile.imwrite(
            output,
            pixels_u16,
            photometric=32803,
            metadata=None,
            software="photon-replay-kit",
            description=description,
            compression=None,
            rowsperstrip=pixels_u16.shape[0],
            extratags=extras
        )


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
            fail(f"{f['path'].name}: frame size differs from reference")

    cfa = args.cfa if args.cfa is not None else ref["cfa"]
    if cfa is None:
        fail("CFAPattern tag missing; pass --cfa 0..3 (0=RGGB 1=GRBG 2=GBRG 3=BGGR)")
    noise_s, noise_o = args.noise if args.noise else ref["noise"] or (0.0, 0.0)

    print(f"burst   : {len(frames)} frames, {w}x{h}, CFA {CFA_NAMES[cfa]} ({cfa}), "
          f"white {ref['white']:.0f}, black {min(ref['black']):.1f}..{max(ref['black']):.1f}")
    print(f"noise   : S={noise_s:.6g} O={noise_o:.6g} (single-frame, raw DN; "
          f"{'overridden' if args.noise else 'from EXIF NoiseProfile'})")

    # 1. ESD4D burst merge (Vulkan)
    motion_mode = args.motion
    if args.tunables and args.tunables.is_file():
        tun_text = args.tunables.read_text(encoding="utf-8", errors="ignore")
        m_align = re.search(r"^\s*alignerSelect\s*=\s*(halide|flownet|off)\s*$", tun_text, re.M)
        if m_align:
            motion_mode = m_align.group(1)

    if motion_mode == "flownet":
        fn_param, fn_bin = find_flownet_models(esd)
        motion_spec = f'flownet "{fn_param.as_posix()}" "{fn_bin.as_posix()}"'
    else:
        motion_spec = motion_mode

    manifest = [f"{w} {h} {cfa} {ref['white']:.0f} {ref['black'][0]:.4g} {ref['black'][1]:.4g} "
                f"{ref['black'][2]:.4g} {ref['black'][3]:.4g} {noise_s:.9g} {noise_o:.9g} {motion_spec}"]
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

    # 2. Извлечение калибровки цвета (AsShotNeutral и Camera->sRGB) из DNG
    with tifffile.TiffFile(ref["path"]) as tf:
        page = tf.pages[0]
        neutral = parse_neutral(page)
        white_csv = args.white or (f"{neutral[0]:.6f},1.000000,{neutral[2]:.6f}" if neutral is not None else None)
        matrix_csv = args.matrix or compute_color_matrix(page, neutral)

    # 3. Нативный запуск post_replay (Vulkan: AMaZE demosaic, SmartNR, tone pipeline)
    # На телефоне после ESD4D используется вычисленный appliedNoise (NoiseModeler.baseModel),
    # делится на число кадров (computeStackingNoiseModel) и умножается на 2^noiseRstr (NativePost.java).
    base_s = float(applied["S"]) if "S" in applied else noise_s
    base_o = float(applied["O"]) if "O" in applied else noise_o
    denoise_mult = 2.0 ** (args.denoise_strength or 0.0)
    post_s = (base_s / len(frames)) * denoise_mult
    post_o = (base_o / len(frames)) * denoise_mult

    post_cmd = [post, "sdr", w, h, 16, "merged.f16", "out.rgba8", f"{post_s:.9g}", f"{post_o:.9g}",
                "--cfa", cfa, "--pipeline-cache", cache]
    if white_csv:
        post_cmd += ["--white", white_csv]
    if matrix_csv:
        post_cmd += ["--matrix", matrix_csv]
    if args.tone:
        post_cmd += ["--tone", args.tone]
    if args.rotation is not None:
        post_cmd += ["--rotation", args.rotation]
    for flag, val in (("--sharpness", args.sharpness), ("--saturation", args.saturation),
                      ("--contrast", args.contrast), ("--shadows", args.shadows)):
        if val is not None:
            post_cmd += [flag, f"{val:.6g}"]
    for pref in args.pref:
        post_cmd += ["--pref", pref]

    proc, post_ms = run(post_cmd, cwd=workdir)
    print(f"post    : {proc.stdout.strip()}")

    # 4. Сохранение DNG и JPG с вшитым EXIF ImageDescription
    rot = args.rotation or 0
    exif_desc = build_exif_description(
        args, len(frames), cfa, base_s, base_o, post_s, post_o, merge_ms, post_ms
    )
    dng_path = args.out / f"{stem}_replay.dng"
    jpg_path = args.out / f"{stem}_replay.jpg"
    write_dng(dng_path, np.rint(np.clip(m32, 0, 1) * 65535).astype("<u2").reshape(h, w),
              ref["path"], exif_desc)
    rgba_to_png((workdir / "out.rgba8").read_bytes(), w, h, jpg_path, rot, exif_desc)

    if args.gainmap:
        gain_cmd = [post, "gainmap", w, h, 16, "merged.f16", "gain.rgba8", f"{post_s:.9g}",
                    f"{post_o:.9g}", "--cfa", cfa, "--pipeline-cache", cache]
        if white_csv:
            gain_cmd += ["--white", white_csv]
        if matrix_csv:
            gain_cmd += ["--matrix", matrix_csv]
        if args.tone:
            gain_cmd += ["--tone", args.tone]
        if args.rotation is not None:
            gain_cmd += ["--rotation", args.rotation]
        for flag, val in (("--sharpness", args.sharpness), ("--saturation", args.saturation),
                          ("--contrast", args.contrast), ("--shadows", args.shadows)):
            if val is not None:
                gain_cmd += [flag, f"{val:.6g}"]
        for pref in args.pref:
            gain_cmd += ["--pref", pref]
        run(gain_cmd, cwd=workdir)
        rgba_to_png((workdir / "gain.rgba8").read_bytes(), w, h, args.out / f"{stem}_gain.png", rot)

    summary = dict(frames=len(frames), width=w, height=h, cfa=CFA_NAMES[cfa], motion=args.motion,
                   merge_ms=round(merge_ms), post_ms=round(post_ms),
                   noise=dict(source="override" if args.noise else "exif", s=noise_s, o=noise_o),
                   post_noise=dict(s=post_s, o=post_o),
                   applied_noise={k: float(v) for k, v in applied.items()},
                   merge_strength=args.merge_strength,
                   denoise_strength=args.denoise_strength,
                   sharpness=args.sharpness,
                   saturation=args.saturation,
                   contrast=args.contrast,
                   shadows=args.shadows,
                   tone=args.tone,
                   tunables=str(args.tunables) if args.tunables else None,
                   exif_description=exif_desc)
    
    (args.out / f"{stem}_report.json").write_text(json.dumps(summary, indent=2))

    if not args.keep_intermediate:
        shutil.rmtree(workdir)

    print(f"output  : {dng_path.name}, {jpg_path.name}"
          + (f", {stem}_gain.png" if args.gainmap else "")
          + f", {stem}_report.json")


if __name__ == "__main__":
    main()