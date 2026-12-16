#!/usr/bin/env python3
"""Replay a PhotonCamera burst through the full native desktop pipeline.

Input : a burst archive saved by the camera app (DCIM/.../<name>.zip with
        <stem>_f00.dng ... <stem>_fNN.dng 16-bit raw frames) or a folder.
Output: <stem>_replay.dng  - merged raw, white level 65535 (same format the
                             phone writes for stacked raws)
        <stem>_replay.jpg  - AMaZE demosaic + SmartNR + tone + sRGB (with EXIF)
        <stem>_gain.png    - HDR gain map (with --gainmap)
        sweeps/<param>/    - parameter sweep test images (with --sweep-*)

Everything in between runs the real PhotonCamera native code:
    esd4d_burst  (Vulkan merge: noise estimate, alignment, KernelNet, combine)
    post_replay  (Vulkan post: demosaic, denoise, tone pipeline, sRGB)

Part of the PhotonCamera desktop replay kit. GPL-3.0.
"""
import argparse
import json
import os 
import re
import shutil
import struct
import subprocess
import sys
import time
import zipfile
from pathlib import Path
import threading
from gui.sysinfo import format_sys_metrics, get_sys_metrics
import numpy as np
import tifffile
from gui.noise_store import lookup_noise_prior

# Android SENSOR_INFO_COLOR_FILTER_ARRANGEMENT codes
CFA_CODES = {(0, 1, 1, 2): 0, (1, 0, 2, 1): 1, (1, 2, 0, 1): 2, (2, 1, 1, 0): 3}
CFA_NAMES = {0: "RGGB", 1: "GRBG", 2: "GBRG", 3: "BGGR"}

# Colorimetry constants from PhotonCamera Converter.java
D50_XYZ = np.array([0.9642, 1.0000, 0.8249], dtype=np.float64)

XYZ_TO_PROPHOTO = np.array([
    [ 1.345753, -0.255603, -0.051025],
    [-0.544426,  1.508096,  0.020472],
    [ 0.000000,  0.000000,  1.211968],
], dtype=np.float64)

PROPHOTO_TO_XYZ = np.array([
    [0.797779, 0.135213, 0.031303],
    [0.288000, 0.711900, 0.000100],
    [0.000000, 0.000000, 0.825105],
], dtype=np.float64)

XYZ_D50_TO_SRGB = np.array([
    [ 3.1338561, -1.6168667, -0.4906146],
    [-0.9787684,  1.9161415,  0.0334540],
    [ 0.0719453, -0.2289914,  1.4052427],
], dtype=np.float64)

STANDARD_ILLUMINANTS = {
    1: 6504, 2: 4230, 3: 2856, 4: 5500, 9: 5500, 10: 6500, 11: 7500,
    12: 6430, 13: 5000, 14: 4230, 15: 3450, 17: 2856, 18: 4874,
    19: 6774, 20: 5503, 21: 6504, 22: 7504, 23: 5003, 24: 3200,
}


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
    p.add_argument("--sensor-matrix", type=str, default=None,
                   help="override 3x3 sensor->intermediate matrix as 9 comma-separated floats")
    p.add_argument("--noise-store", type=Path,
                   default=Path(__file__).resolve().parent / "presets" / "_phone_base.json",
                   help="JSON with adaptive_noise_model from phone backup")
    p.add_argument("--craw-unpack", type=Path, default=None, help="path to craw_unpack binary")
    p.add_argument("--pref", action="append", default=[], metavar="KEY=VALUE",
                   help="override a post_replay tunable preference (repeatable)")
    p.add_argument("--gainmap", action="store_true", help="also render the HDR gain map")
    p.add_argument("--keep-intermediate", action="store_true", help="keep unpacked frames and manifest")
    p.add_argument("--esd4d", type=Path, default=None, help="path to esd4d_burst")
    p.add_argument("--post", type=Path, default=None, help="path to post_replay")
    p.add_argument("--build", type=Path, default=Path(__file__).resolve().parent / "build" / "esd4d",
                   help="build directory holding esd4d_burst and postpipeline/post_replay")
    # Parameter sweep mode
    p.add_argument("--sweep-target", choices=["main", "esd4d", "post"], default=None,
                   help="run an automated parameter sweep on main/esd4d/post")
    p.add_argument("--sweep-key", type=str, default=None,
                   help="parameter key/id to sweep")
    p.add_argument("--sweep-name", type=str, default=None,
                   help="clean folder/file label for the swept parameter")
    p.add_argument("--sweep-values", type=str, default=None,
                   help="comma-separated values to test in sweep mode")
    p.add_argument("--step-timeout", type=float, default=90.0, metavar="SEC",
                   help="timeout in seconds per esd4d_burst/post_replay call (0 = no limit, default: 90)")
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
            fail(f"binary not found: {b}\nbuild locally or pass --build/--esd4d/--post")
    return esd, post


def find_flownet_models(esd_bin):
    kit_root = Path(__file__).resolve().parent
    for folder in (esd_bin.parent, kit_root / "PhotonCamera" / "app" / "src" / "main" / "assets" / "models"):
        param = folder / "flownet_flat.ncnn.param"
        weights = folder / "flownet_flat.ncnn.bin"
        if param.is_file() and weights.is_file():
            return param.resolve(), weights.resolve()
    fail(f"FlowNet models (flownet_flat.ncnn.param/.bin) not found in {esd_bin.parent}")


def find_craw_unpack(args, esd_bin):
    cand = resolve_binary((args.craw_unpack or esd_bin.parent / "craw_unpack").resolve())
    if not cand.is_file():
        fail(f"craw_unpack binary not found: {cand}")
    return cand


def is_craw_file(path):
    if not path.is_file():
        return False
    if path.suffix.lower() == ".craw":
        return True
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == b"CRAW"
    except OSError:
        return False


def unpack_craw(craw_path, workdir, craw_bin):
    stage_file(craw_path, workdir / "input.craw")
    unpack_dir = workdir / "craw_unpacked"
    run([craw_bin, "input.craw", unpack_dir.name], cwd=workdir)

    meta = json.loads((unpack_dir / "meta.json").read_text(encoding="utf-8"))
    s = meta.get("sensor") or {}
    w, h = int(s["width"]), int(s["height"])
    cfa = {"RGGB": 0, "GRBG": 1, "GBRG": 2, "BGGR": 3}.get(str(s.get("cfa", "")).upper())
    white = float(s.get("white_level", 65535.0))
    black = as_black_levels(s.get("black_level", [0.0] * 4))

    neutral = None
    if isinstance(s.get("white_point"), list) and len(s["white_point"]) >= 3:
        wp = [float(x) for x in s["white_point"][:3]]
        neutral = np.array([wp[0] / wp[1], 1.0, wp[2] / wp[1]], dtype=np.float64) if wp[1] > 0 else np.array(wp, dtype=np.float64)

    sensor_matrix_csv = None
    if isinstance(s.get("sensor_to_intermediate"), list) and len(s["sensor_to_intermediate"]) == 9:
        sensor_matrix_csv = ",".join(f"{float(x):.6f}" for x in s["sensor_to_intermediate"])
    matrix_csv = None
    if isinstance(s.get("intermediate_to_srgb"), list) and len(s["intermediate_to_srgb"]) == 9:
        matrix_csv = ",".join(f"{float(x):.6f}" for x in s["intermediate_to_srgb"])

    gainmap_dims = None
    if isinstance(s.get("gain_map"), list) and s.get("gain_map_width") and s.get("gain_map_height"):
        mw, mh = int(s["gain_map_width"]), int(s["gain_map_height"])
        if len(s["gain_map"]) == 4 * mw * mh:
            grid = np.array(s["gain_map"], dtype=np.float32).reshape(mh, mw, 4)
            (workdir / "gainmap.bin").write_bytes(
                struct.pack("<ii", mw, mh) + np.ascontiguousarray(grid, dtype="<f2").tobytes()
            )
            gainmap_dims = (mw, mh)

    noise = None
    raw_np = s.get("photon_noise_profile")
    if not (isinstance(raw_np, list) and len(raw_np) == 6):
        cand_np = s.get("noise_profile")
        if isinstance(cand_np, list) and len(cand_np) == 6 and not isinstance(cand_np[0], list):
            raw_np = cand_np
    if isinstance(raw_np, list) and len(raw_np) == 6:
        pairs = [float(x) for x in raw_np]
        noise = (sum(pairs[0::2]) / 3.0, sum(pairs[1::2]) / 3.0)

    cam_obj = meta.get("camera") or {}
    lens_obj = meta.get("lens") or {}
    camera_id = cam_obj.get("camera_id")
    make = str(cam_obj.get("make") or "")
    model = str(cam_obj.get("model") or "")
    focal_mm = None
    for fk in ("focal_length", "focal_lengths"):
        fv = lens_obj.get(fk)
        if isinstance(fv, list) and fv:
            fv = fv[0]
        if fv is not None:
            try:
                focal_mm = float(fv)
                break
            except (ValueError, TypeError):
                pass
    video_rot = (meta.get("video") or {}).get("rotation")

    frames_info = []
    for idx, line in enumerate((unpack_dir / "index.txt").read_text(encoding="utf-8").splitlines()):
        parts = line.split()
        if len(parts) < 5:
            continue
        raw_name, meta_name = parts[0], parts[1]
        fmeta = json.loads((unpack_dir / meta_name).read_text(encoding="utf-8"))
        merge_idx = int(fmeta.get("photon_merge_index", -1))
        if focal_mm is None and fmeta.get("focal_length") is not None:
            try:
                focal_mm = float(fmeta["focal_length"])
            except (ValueError, TypeError):
                pass
        shutil.move(str(unpack_dir / raw_name), str(workdir / raw_name))
        frames_info.append({
            "plane_name": raw_name,
            "iso": int(fmeta.get("iso", 100)),
            "layer": float(fmeta.get("layer_mpy", 1.0)),
            "merge_idx": merge_idx if merge_idx >= 0 else idx,
        })

    frames_info.sort(key=lambda x: x["merge_idx"])
    return {
        "w": w, "h": h, "cfa": cfa, "white": white, "black": black,
        "noise": noise, "neutral": neutral,
        "sensor_matrix_csv": sensor_matrix_csv, "matrix_csv": matrix_csv,
        "gainmap_dims": gainmap_dims, "video_rot": video_rot,
        "camera_id": camera_id, "make": make, "model": model, "focal_mm": focal_mm,
        "frames": frames_info,
    }


def write_dng_from_craw(output, pixels_u16, cfa_code, neutral, camera_info, description):
    from fractions import Fraction
    cfa_bytes = {0: bytes([0, 1, 1, 2]), 1: bytes([1, 0, 2, 1]),
                 2: bytes([1, 2, 0, 1]), 3: bytes([2, 1, 1, 0])}[cfa_code]
    extras = [
        (254, 4, 1, 0, False),
        (33421, 3, 2, (2, 2), False),
        (33422, 1, 4, cfa_bytes, False),
        (34855, 3, 1, int(camera_info.get("iso") or 100), False),
        (50706, 1, 4, b"\x01\x04\x00\x00", False),
        (50707, 1, 4, b"\x01\x03\x00\x00", False),
        (50714, 4, 4, (0, 0, 0, 0), False),
        (50717, 4, 1, 65535, False),
    ]
    if camera_info.get("make"):
        m = str(camera_info["make"])
        extras.append((271, 2, len(m) + 1, m, False))
    if camera_info.get("model"):
        m = str(camera_info["model"])
        extras.append((272, 2, len(m) + 1, m, False))
    if neutral is not None:
        rats = tuple((Fraction(float(v)).limit_denominator(100000).numerator,
                      Fraction(float(v)).limit_denominator(100000).denominator) for v in neutral[:3])
        extras.append((50728, 5, 3, rats, False))
    extras.sort(key=lambda x: x[0])
    tifffile.imwrite(
        output, pixels_u16, photometric=32803, metadata=None,
        software="photon-replay-kit", description=description,
        compression=None, rowsperstrip=pixels_u16.shape[0], extratags=extras,
    )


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


def read_int_tag(page, code, default):
    tag = page.tags.get(code)
    if not tag:
        return default
    val = tag.value
    if isinstance(val, (list, tuple)):
        val = val[0]
    return int(val)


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


def normalize_fm(m):
    """Converter.normalizeFM: normalize matrix rows so [1, 1, 1] maps to D50_XYZ."""
    xyz = m @ np.ones(3, dtype=np.float64)
    xyz = np.where(np.abs(xyz) > 1e-9, xyz, 1.0)
    return np.diag(D50_XYZ / xyz) @ m


def read_matrix_tag(page, code):
    tag = page.tags.get(code)
    if not tag:
        return None
    vals = parse_rationals(tag.value)
    if len(vals) < 9:
        return None
    mat = np.array(vals[:9], dtype=np.float64).reshape(3, 3)
    if np.any(np.sum(np.abs(mat), axis=1) == 0.0):
        return None
    return mat


def find_dng_interpolation_factor(ref1, ref2, cc1, cc2, cm1_norm, cm2_norm, neutral):
    """Exact port of Converter.findDngInterpolationFactor from PhotonCamera."""
    t1 = STANDARD_ILLUMINANTS.get(ref1, -1)
    t2 = STANDARD_ILLUMINANTS.get(ref2, -1)
    if t1 == -1 or t2 == -1 or t1 == t2:
        return 0.0

    xyz_to_cam1 = cc1 @ cm1_norm
    xyz_to_cam2 = cc2 @ cm2_norm
    lower = float(min(t1, t2))
    upper = float(max(t1, t2))

    factor = 0.5
    old_factor = factor
    for _ in range(30):
        interp_xyz_to_cam = xyz_to_cam1 * (1.0 - factor) + xyz_to_cam2 * factor
        try:
            inv_xyz_to_cam = np.linalg.inv(interp_xyz_to_cam)
        except np.linalg.LinAlgError:
            break
        guess = inv_xyz_to_cam @ neutral
        s = float(guess[0] + guess[1] + guess[2])
        x, y = (guess[0] / s, guess[1] / s) if s > 1e-9 else (0.3127, 0.3290)
        denom = y - 0.1858
        if abs(denom) < 1e-9:
            denom = -1e-9 if denom < 0 else 1e-9
        n = (x - 0.332) / denom
        cct = -449.0 * (n ** 3) + 3525.0 * (n ** 2) - 6823.3 * n + 5520.33

        if cct <= lower:
            new_f = 1.0
        elif cct >= upper:
            new_f = 0.0
        else:
            new_f = (1.0 / cct - 1.0 / upper) / (1.0 / lower - 1.0 / upper)
        if lower == t1:
            new_f = 1.0 - new_f

        factor = 0.5 * (new_f + old_factor)
        if abs(old_factor - factor) <= 0.0001:
            break
        old_factor = factor
    return factor


def compute_color_matrix(page, neutral):
    """Exact port of Parameters.ReCalcColor + Converter.calculateCameraToXYZD50Transform."""
    cm1 = read_matrix_tag(page, 50721)  # ColorMatrix1
    if cm1 is None:
        return None
    cm2 = read_matrix_tag(page, 50722)  # ColorMatrix2
    if cm2 is None:
        cm2 = cm1.copy()

    cc1 = read_matrix_tag(page, 50723)  # CameraCalibration1
    if cc1 is None:
        cc1 = np.eye(3, dtype=np.float64)
    cc2 = read_matrix_tag(page, 50724)  # CameraCalibration2
    if cc2 is None:
        cc2 = cc1.copy()

    fm1 = read_matrix_tag(page, 50964)  # ForwardMatrix1
    fm2 = read_matrix_tag(page, 50965)  # ForwardMatrix2
    if fm1 is None and fm2 is None:
        try:
            fm1 = np.linalg.inv(cm1)
            fm2 = np.linalg.inv(cm2)
        except np.linalg.LinAlgError:
            return None
    elif fm1 is None:
        fm1 = fm2.copy()
    elif fm2 is None:
        fm2 = fm1.copy()

    fm1_norm = normalize_fm(fm1)
    fm2_norm = normalize_fm(fm2)
    cm1_norm = normalize_fm(cm1)
    cm2_norm = normalize_fm(cm2)

    cam_neutral = neutral if (neutral is not None and np.all(neutral > 0)) else np.ones(3, dtype=np.float64)

    ref1 = read_int_tag(page, 50778, 17)  # CalibrationIlluminant1 (17 = StdA)
    ref2 = read_int_tag(page, 50779, 21 if page.tags.get(50722) else ref1)  # 21 = D65

    factor = find_dng_interpolation_factor(ref1, ref2, cc1, cc2, cm1_norm, cm2_norm, cam_neutral)

    interp_cc = cc1 * (1.0 - factor) + cc2 * factor
    try:
        inv_interp_cc = np.linalg.inv(interp_cc)
    except np.linalg.LinAlgError:
        inv_interp_cc = np.eye(3, dtype=np.float64)

    ref_neutral = np.maximum(inv_interp_cc @ cam_neutral, 1e-6)
    max_neutral = float(np.max(ref_neutral))
    d_mat = np.diag(max_neutral / ref_neutral)

    interp_fm = fm1_norm * (1.0 - factor) + fm2_norm * factor
    sensor_to_xyz = interp_fm @ (d_mat @ inv_interp_cc)

    sensor_to_prophoto = XYZ_TO_PROPHOTO @ sensor_to_xyz
    prophoto_to_srgb = XYZ_D50_TO_SRGB @ PROPHOTO_TO_XYZ
    m_total = prophoto_to_srgb @ sensor_to_prophoto

    return ",".join(f"{x:.6f}" for x in m_total.flatten())


def extract_dng_gainmap(page, cfa_code, out_path):
    """Extract 2D lens-shading GainMap (Opcode 9) from OpcodeList2 (51009) as RGBA16F."""
    tag = page.tags.get(51009)  # OpcodeList2
    if not tag or not tag.value:
        return None
    raw = bytes(tag.value) if not isinstance(tag.value, (bytes, bytearray)) else tag.value
    if len(raw) < 4:
        return None

    num_opcodes = struct.unpack_from(">I", raw, 0)[0]
    offset = 4
    single_planes = {}
    grid_h = grid_w = None

    cfa_pattern = {0: (0, 1, 1, 2), 1: (1, 0, 2, 1), 2: (1, 2, 0, 1), 3: (2, 1, 1, 0)}.get(cfa_code, (0, 1, 1, 2))

    for _ in range(num_opcodes):
        if offset + 16 > len(raw):
            break
        opcode_id, _ver, _flags, size = struct.unpack_from(">4I", raw, offset)
        offset += 16
        if offset + size > len(raw):
            break
        body = raw[offset : offset + size]
        offset += size

        if opcode_id != 9 or size < 76:
            continue
        top, left, _bottom, _right, _plane, _planes, _rp, _cp, map_v, map_h = struct.unpack_from(">10I", body, 0)
        map_planes = struct.unpack_from(">I", body, 72)[0]
        count = map_v * map_h * map_planes
        if 76 + count * 4 > len(body) or map_v < 1 or map_h < 1:
            continue
        floats = np.frombuffer(body, dtype=">f4", count=count, offset=76).astype(np.float32)

        if map_planes == 4:
            grid = floats.reshape(map_v, map_h, 4)
            out_path.write_bytes(struct.pack("<ii", map_h, map_v) + np.ascontiguousarray(grid, dtype="<f2").tobytes())
            return map_h, map_v
        if map_planes == 1:
            grid_h, grid_w = map_v, map_h
            site = (top % 2) * 2 + (left % 2)
            single_planes[site] = floats.reshape(map_v, map_h)

    if len(single_planes) == 4 and grid_h and grid_w:
        r_plane = g1_plane = g2_plane = b_plane = None
        for site in range(4):
            color = cfa_pattern[site]
            if color == 0:
                r_plane = single_planes[site]
            elif color == 2:
                b_plane = single_planes[site]
            elif g1_plane is None:
                g1_plane = single_planes[site]
            else:
                g2_plane = single_planes[site]
        if all(p is not None for p in (r_plane, g1_plane, g2_plane, b_plane)):
            grid = np.stack([r_plane, g1_plane, g2_plane, b_plane], axis=-1)
            out_path.write_bytes(struct.pack("<ii", grid_w, grid_h) + np.ascontiguousarray(grid, dtype="<f2").tobytes())
            return grid_w, grid_h
    return None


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
        iso = read_int_tag(page, 34855, 100)

        profiles = tag_values(page, 51041)
        desc_vals = tag_values(page, 270)
        description = "\n".join(str(v) for v in desc_vals if v)
        make_t = tag_values(page, 271)
        model_t = tag_values(page, 272)
        focal_t = tag_values(page, 37386)
        make = str(make_t[0]).strip() if make_t else ""
        model = str(model_t[0]).strip() if model_t else ""
        focal_mm = parse_rationals(focal_t[0])[0] if focal_t else None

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
    cam_m = re.search(r"CameraID\s*=\s*([^\s]+)", description)
    return dict(
        path=path, raw=raw, black=black, white=white, cfa=cfa_code, iso=iso,
        noise=noise, layer=float(layer.group(1)) if layer else 1.0,
        camera_id=cam_m.group(1).strip() if cam_m else None,
        make=make, model=model, focal_mm=focal_mm,
    )


class StepError(RuntimeError):
    def __init__(self, msg, is_timeout=False, metrics=None):
        super().__init__(msg)
        self.is_timeout = is_timeout
        self.metrics = metrics


class _RunResult:
    def __init__(self, returncode, stdout, stderr):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _kill_proc_tree(proc):
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run(cmd, timeout_s=None, **kw):
    t0 = time.time()
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.Popen(
        [str(c) for c in cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creation_flags,
        **kw,
    )
    out_chunks, err_chunks = [], []

    def _drain(pipe, buf):
        try:
            for chunk in iter(lambda: pipe.read(4096), ""):
                buf.append(chunk)
        finally:
            try:
                pipe.close()
            except Exception:
                pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
    t_out.start()
    t_err.start()

    limit = float(timeout_s) if (timeout_s is not None and float(timeout_s) > 0) else None
    timed_out = False
    try:
        proc.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_proc_tree(proc)
        try:
            proc.wait(timeout=3)
        except Exception:
            pass

    t_out.join(timeout=2)
    t_err.join(timeout=2)
    dt = (time.time() - t0) * 1000
    stdout_txt = "".join(out_chunks)
    stderr_txt = "".join(err_chunks)

    if timed_out:
        metrics = get_sys_metrics(force=True)
        tail = "\n".join(stderr_txt.splitlines()[-20:])
        if tail:
            sys.stderr.write(tail + "\n")
        sys.stderr.write(f"[WARN] Step timed out after {limit:.0f}s ({format_sys_metrics(metrics)})\n")
        sys.stderr.flush()
        raise StepError(f"таймаут шага ({limit:.0f} с)", is_timeout=True, metrics=metrics)

    if proc.returncode:
        metrics = get_sys_metrics(force=True)
        err_msg = stderr_txt.strip() or stdout_txt.strip()
        tail = stderr_txt[-4000:] if stderr_txt else stdout_txt[-4000:]
        if tail:
            sys.stderr.write(tail + "\n")
        sys.stderr.write(f"[WARN] Command exited with code {proc.returncode} ({format_sys_metrics(metrics)})\n")
        sys.stderr.flush()
        short_err = err_msg.splitlines()[-1] if err_msg else f"exit code {proc.returncode}"
        raise StepError(f"ошибка процесса (код {proc.returncode}, {dt:.0f} мс): {short_err}", is_timeout=False, metrics=metrics)

    return _RunResult(proc.returncode, stdout_txt, stderr_txt), dt


def rgba_to_png(data, width, height, path, rotation=0, exif_description=None):
    from PIL import Image
    plane = np.frombuffer(data, np.uint8)
    out_w, out_h = (height, width) if rotation in (90, 270) else (width, height)
    image = Image.frombytes("RGBA", (out_w, out_h), plane.tobytes())
    if path.suffix.lower() in (".jpg", ".jpeg"):
        image = image.convert("RGB")
        if exif_description:
            exif = Image.Exif()
            exif[270] = exif_description.encode("ascii", "replace").decode("ascii")
            exif[305] = "photon-replay-kit"
            image.save(path, quality=95, exif=exif.tobytes())
            return
    image.save(path, quality=95)


def build_exif_description(frames_count, cfa, motion_mode, sharp, sat, contrast, shadows,
                           denoise_str, merge_str, fixed_noise, has_gainmap,
                           base_s, base_o, post_s, post_o, merge_ms, post_ms,
                           esd_lines, tone, post_prefs):
    """Build EXIF ImageDescription matching Parameters.describe() in PhotonCamera."""
    s_val = sharp if sharp is not None else 0.20
    sat_val = sat if sat is not None else 1.00
    c_val = contrast if contrast is not None else 0.00
    sh_val = shadows if shadows is not None else 0.00
    dn_val = denoise_str if denoise_str is not None else 0.00
    mg_val = merge_str if merge_str is not None else 0.00

    lines = [
        "parameters:",
        f" hasGainMap={bool(has_gainmap)}",
        f" FrameCount={frames_count}",
        f" CFA={CFA_NAMES[cfa]} ({cfa})",
        f" Motion={motion_mode}",
        f" Sharp={s_val:.2f}",
        f" Sat={sat_val:.2f}",
        f" Contrast={c_val:.2f}",
        f" Denoise={dn_val:.2f}",
        f" Noise Merging={mg_val:.2f}",
        f" Shadows={sh_val:.2f}",
        f" FixedNoise={bool(fixed_noise)}",
        f" AppliedNoiseS={base_s:.6g}",
        f" AppliedNoiseO={base_o:.6g}",
        f" PostNoiseS={post_s:.6g}",
        f" PostNoiseO={post_o:.6g}",
        f" TotalProcessingTime={round(merge_ms + post_ms)}ms",
        f" MergeTime={round(merge_ms)}ms",
        f" PostProcessingTime={round(post_ms)}ms",
    ]

    tunable_lines = [f" [ESD4D] {line}" for line in esd_lines]
    if tone:
        tunable_lines.append(f" [POST] pref_tunable_postpipeline_tonepipeline={tone}")
    for pref in post_prefs:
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


def override_kv_list(items, key, value):
    prefix = f"{key}="
    filtered = [item for item in items if not item.startswith(prefix)]
    filtered.append(f"{key}={value}")
    return filtered


def stage_file(src, dst):
    if dst.exists():
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def run_esd4d(esd, workdir, cache, w, h, cfa, ref, noise_s, noise_o, frame_entries,
              motion_arg, merge_strength, fixed_noise, esd_lines, noise_prior=None,
              step_timeout=None):
    motion_mode = motion_arg
    for line in esd_lines:
        m = re.match(r"^\s*alignerSelect\s*=\s*(halide|flownet|off)\s*$", line)
        if m:
            motion_mode = m.group(1)

    if motion_mode == "flownet":
        fn_param, fn_bin = find_flownet_models(esd)
        stage_file(fn_param, workdir / "flownet_flat.ncnn.param")
        stage_file(fn_bin, workdir / "flownet_flat.ncnn.bin")
        motion_spec = 'flownet "flownet_flat.ncnn.param" "flownet_flat.ncnn.bin"'
    else:
        motion_spec = motion_mode

    header = (f"{w} {h} {cfa} {ref['white']:.0f} {ref['black'][0]:.4g} {ref['black'][1]:.4g} "
              f"{ref['black'][2]:.4g} {ref['black'][3]:.4g} {noise_s:.9g} {noise_o:.9g} {motion_spec}")
    (workdir / "manifest.txt").write_text("\n".join([header] + frame_entries) + "\n", encoding="utf-8", newline="\n")

    merge_cmd = [esd, "manifest.txt", "merged.f16", "--pipeline-cache", cache.name, "--export-kernels", "kernels.bin"]
    if merge_strength is not None:
        merge_cmd += ["--merge-strength", f"{merge_strength}"]
    if esd_lines:
        tun_path = workdir / "step_tunables.txt"
        tun_path.write_text("\n".join(esd_lines) + "\n", encoding="utf-8", newline="\n")
        merge_cmd += ["--tunables", tun_path.name]
    if noise_prior and not fixed_noise:
        merge_cmd += ["--noise-prior", f"{noise_prior['s']:.9g}", f"{noise_prior['o']:.9g}"]
    if fixed_noise:
        merge_cmd += ["--fixed-noise"]

    proc, merge_ms = run(merge_cmd, cwd=workdir, timeout_s=step_timeout)
    noise_line = re.search(r"Noise S=\S+ O=\S+", proc.stdout)
    applied = dict(re.findall(r"(\w+)=(\S+)", noise_line.group(0))) if noise_line else {}
    return merge_ms, applied, noise_line.group(0) if noise_line else "not reported", motion_mode


def run_post(post, workdir, cache, w, h, cfa, frames_count, base_s, base_o, denoise_strength,
             white_csv, matrix_csv, tone, rotation, sharpness, saturation, contrast, shadows,
             post_prefs, mode="sdr", out_name="out.rgba8", sensor_matrix_csv=None,
             step_timeout=None):
    denoise_mult = 2.0 ** (denoise_strength or 0.0)
    post_s = (base_s / frames_count) * denoise_mult
    post_o = (base_o / frames_count) * denoise_mult

    post_cmd = [post, mode, w, h, 16, "merged.f16", out_name, f"{post_s:.9g}", f"{post_o:.9g}",
                "--cfa", cfa, "--pipeline-cache", cache.name]
    if (workdir / "kernels.bin").is_file():
        post_cmd += ["--kernels", "kernels.bin"]
    if (workdir / "gainmap.bin").is_file():
        post_cmd += ["--gainmap-file", "gainmap.bin"]
    if white_csv:
        post_cmd += ["--white", white_csv]
    if sensor_matrix_csv:
        post_cmd += ["--sensor-matrix", sensor_matrix_csv]
    if matrix_csv:
        post_cmd += ["--matrix", matrix_csv]
    if tone:
        post_cmd += ["--tone", tone]
    if rotation is not None:
        post_cmd += ["--rotation", rotation]
    for flag, val in (("--sharpness", sharpness), ("--saturation", saturation),
                      ("--contrast", contrast), ("--shadows", shadows)):
        if val is not None:
            post_cmd += [flag, f"{val:.6g}"]
    for pref in post_prefs:
        post_cmd += ["--pref", pref]

    proc, post_ms = run(post_cmd, cwd=workdir, timeout_s=step_timeout)
    return post_ms, post_s, post_o, proc.stdout.strip()


def main():
    args = parse_args()
    esd, post = find_binaries(args)
    args.out.mkdir(parents=True, exist_ok=True)

    burst_input = args.burst
    if burst_input.is_dir():
        craws = sorted(burst_input.glob("*.craw"), key=lambda p: p.stat().st_mtime, reverse=True)
        dngs = sorted(burst_input.glob("*_f[0-9][0-9].dng"))
        zips = sorted(burst_input.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not dngs and not zips and craws:
            burst_input = craws[0]

    stem = re.sub(r"\.(zip|craw)$", "", burst_input.name, flags=re.I) if burst_input.is_file() else burst_input.name
    workdir = args.out / f"{stem}_work"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir()
    cache = workdir / "pipeline-cache"

    esd_base_lines = []
    if args.tunables:
        if not args.tunables.is_file():
            fail(f"tunables file not found: {args.tunables}")
        for raw_line in args.tunables.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = raw_line.strip()
            if s and not s.startswith("#"):
                esd_base_lines.append(s)

    ref_dng_path = None
    if is_craw_file(burst_input):
        source_type = "CRAW"
        craw_bin = find_craw_unpack(args, esd)
        cinfo = unpack_craw(burst_input, workdir, craw_bin)
        w, h = cinfo["w"], cinfo["h"]
        cfa = args.cfa if args.cfa is not None else cinfo["cfa"]
        if cfa is None:
            fail("CFA missing in CRAW; pass --cfa 0..3")
        ref = {"white": cinfo["white"], "black": cinfo["black"]}
        noise_s, noise_o = args.noise if args.noise else cinfo["noise"] or (0.0, 0.0)
        noise_source = "override" if args.noise else ("CRAW photon_noise_profile" if cinfo["noise"] else "none")
        frame_entries = [f'"{fi["plane_name"]}" u16 {fi["layer"]:.6g} {fi["iso"]}' for fi in cinfo["frames"]]
        frames_count = len(cinfo["frames"])
        ref_iso = cinfo["frames"][0]["iso"]
        neutral = cinfo["neutral"]
        white_csv = args.white or (f"{neutral[0]:.6f},1.000000,{neutral[2]:.6f}" if neutral is not None else None)
        sensor_matrix_csv = args.sensor_matrix or cinfo["sensor_matrix_csv"]
        matrix_csv = args.matrix or cinfo["matrix_csv"]
        gainmap_dims = cinfo["gainmap_dims"]
        effective_rot = args.rotation if args.rotation is not None else cinfo["video_rot"]
        camera_id, make, model, focal_mm = cinfo["camera_id"], cinfo["make"], cinfo["model"], cinfo["focal_mm"]
    else:
        source_type = "ZIP"
        frames = [read_frame(p, args.noise_profile_occurrence) for p in unpack_burst(burst_input, workdir)]
        ref = frames[0]
        ref_dng_path = ref["path"]
        h, w = ref["raw"].shape
        for f in frames:
            if f["raw"].shape != (h, w):
                fail(f"{f['path'].name}: frame size differs from reference")
        cfa = args.cfa if args.cfa is not None else ref["cfa"]
        if cfa is None:
            fail("CFAPattern tag missing; pass --cfa 0..3 (0=RGGB 1=GRBG 2=GBRG 3=BGGR)")
        noise_s, noise_o = args.noise if args.noise else ref["noise"] or (0.0, 0.0)
        noise_source = "override" if args.noise else "EXIF NoiseProfile"
        frame_entries = []
        for f in frames:
            plane = workdir / f["path"].name.replace(".dng", ".u16")
            plane.write_bytes(np.ascontiguousarray(f["raw"], dtype="<u2").tobytes())
            frame_entries.append(f'"{plane.name}" u16 {f["layer"]:.6g} {f["iso"]}')
        frames_count = len(frames)
        ref_iso = ref["iso"]
        with tifffile.TiffFile(ref["path"]) as tf:
            page = tf.pages[0]
            neutral = parse_neutral(page)
            white_csv = args.white or (f"{neutral[0]:.6f},1.000000,{neutral[2]:.6f}" if neutral is not None else None)
            sensor_matrix_csv = args.sensor_matrix
            matrix_csv = args.matrix or compute_color_matrix(page, neutral)
            gainmap_dims = extract_dng_gainmap(page, cfa, workdir / "gainmap.bin")
        effective_rot = args.rotation
        camera_id, make, model, focal_mm = ref["camera_id"], ref["make"], ref["model"], ref["focal_mm"]

    fixed_noise = bool(args.fixed_noise or args.noise)
    noise_prior = None
    if not fixed_noise and args.noise_store and args.noise_store.is_file():
        noise_prior = lookup_noise_prior(args.noise_store, w, h, ref_iso, camera_id=camera_id)

    has_gainmap = gainmap_dims is not None
    rot = effective_rot or 0
    camera_info = {
        "source": source_type,
        "make": make,
        "model": model,
        "camera_id": camera_id,
        "width": w,
        "height": h,
        "frames": frames_count,
        "cfa": CFA_NAMES[cfa],
        "iso": ref_iso,
        "focal_mm": round(focal_mm, 2) if focal_mm else None,
        "has_gainmap": has_gainmap,
        "noise_source": "DynamicNoiseStore" if noise_prior else noise_source,
        "noise_prior": noise_prior,
    }

    cam_title = " ".join(x for x in (make, model) if x) or "Unknown camera"
    focal_txt = f" | {focal_mm:.2f}mm" if focal_mm else ""
    print(f"camera  : {cam_title} | ID={camera_id or '?'} | {w}x{h} | ISO {ref_iso}{focal_txt} | {source_type}", flush=True)
    print(f"burst   : {frames_count} frames, {w}x{h}, CFA {CFA_NAMES[cfa]} ({cfa}), "
          f"white {ref['white']:.0f}, black {min(ref['black']):.1f}..{max(ref['black']):.1f}", flush=True)
    print(f"noise   : S={noise_s:.6g} O={noise_o:.6g} ({noise_source})", flush=True)
    if noise_prior:
        print(f"prior   : DynamicNoiseStore ID={noise_prior['physical_id']} "
              f"({noise_prior['bin_samples']} bin / {noise_prior['total_samples']} total samples): "
              f"S={noise_prior['s']:.6g} O={noise_prior['o']:.6g}", flush=True)
    if gainmap_dims:
        print(f"gainmap : {gainmap_dims[0]}x{gainmap_dims[1]} lens shading grid ({source_type})", flush=True)

    step_timeout = args.step_timeout if args.step_timeout and args.step_timeout > 0 else None

    # --------------------------------------------------------- SWEEP MODE --
    if args.sweep_target:
        if not args.sweep_key or not args.sweep_values:
            fail("--sweep-target requires --sweep-key and --sweep-values")
        values = [v.strip() for v in args.sweep_values.split(",") if v.strip()]
        if not values:
            fail("--sweep-values is empty")

        sweep_name = re.sub(r'[<>:"/\\|?*\s]+', "_", (args.sweep_name or args.sweep_key).strip())
        sweep_dir = args.out / "sweeps" / sweep_name
        if sweep_dir.exists():
            shutil.rmtree(sweep_dir)
        sweep_dir.mkdir(parents=True)

        esd4d_affected = (args.sweep_target == "esd4d") or (
            args.sweep_target == "main" and args.sweep_key == "merge_strength"
        )
        print(f"sweep   : {sweep_name} ({args.sweep_target}) -> {len(values)} values: {', '.join(values)}", flush=True)
        print(f"folder  : {sweep_dir}", flush=True)

        if not esd4d_affected:
            try:
                merge_ms, applied, noise_txt, motion_mode = run_esd4d(
                    esd, workdir, cache, w, h, cfa, ref, noise_s, noise_o, frame_entries,
                    args.motion, args.merge_strength, fixed_noise, esd_base_lines,
                    noise_prior=noise_prior, step_timeout=step_timeout,
                )
            except StepError as exc:
                fail(str(exc))
            print(f"esd4d   : merged once in {merge_ms:.0f} ms; {noise_txt}", flush=True)
            base_s = float(applied["S"]) if "S" in applied else noise_s
            base_o = float(applied["O"]) if "O" in applied else noise_o

        report_items = []
        for idx, val in enumerate(values, 1):
            step_merge_str = args.merge_strength
            step_denoise_str = args.denoise_strength
            step_sharp = args.sharpness
            step_sat = args.saturation
            step_contrast = args.contrast
            step_shadows = args.shadows
            step_tone = args.tone
            step_esd_lines = list(esd_base_lines)
            step_prefs = list(args.pref)

            if args.sweep_target == "main":
                fval = float(val)
                if args.sweep_key == "merge_strength":
                    step_merge_str = fval
                elif args.sweep_key == "denoise_strength":
                    step_denoise_str = fval
                elif args.sweep_key == "sharpness":
                    step_sharp = fval
                elif args.sweep_key == "saturation":
                    step_sat = fval
                elif args.sweep_key == "contrast":
                    step_contrast = fval
                elif args.sweep_key == "shadows":
                    step_shadows = fval
                else:
                    fail(f"unknown main sweep key: {args.sweep_key}")
            elif args.sweep_target == "esd4d":
                step_esd_lines = override_kv_list(step_esd_lines, args.sweep_key, val)
            elif args.sweep_target == "post":
                if args.sweep_key == "pref_tunable_postpipeline_tonepipeline":
                    step_tone = None
                step_prefs = override_kv_list(step_prefs, args.sweep_key, val)

            print(f"[{idx}/{len(values)}] running {sweep_name}={val} ...", flush=True)
            rgba_tmp = workdir / "out.rgba8"
            if rgba_tmp.exists():
                rgba_tmp.unlink()

            try:
                if esd4d_affected:
                    merged_tmp = workdir / "merged.f16"
                    if merged_tmp.exists():
                        merged_tmp.unlink()
                    merge_ms, applied, noise_txt, motion_mode = run_esd4d(
                        esd, workdir, cache, w, h, cfa, ref, noise_s, noise_o, frame_entries,
                        args.motion, step_merge_str, fixed_noise, step_esd_lines,
                        noise_prior=noise_prior, step_timeout=step_timeout,
                    )
                    base_s = float(applied["S"]) if "S" in applied else noise_s
                    base_o = float(applied["O"]) if "O" in applied else noise_o

                post_ms, post_s, post_o, _ = run_post(
                    post, workdir, cache, w, h, cfa, frames_count, base_s, base_o, step_denoise_str,
                    white_csv, matrix_csv, step_tone, effective_rot, step_sharp, step_sat,
                    step_contrast, step_shadows, step_prefs, mode="sdr", out_name="out.rgba8",
                    sensor_matrix_csv=sensor_matrix_csv, step_timeout=step_timeout,
                )

                exif_desc = build_exif_description(
                    frames_count, cfa, motion_mode, step_sharp, step_sat, step_contrast, step_shadows,
                    step_denoise_str, step_merge_str, fixed_noise, has_gainmap,
                    base_s, base_o, post_s, post_o, merge_ms, post_ms,
                    step_esd_lines, step_tone, step_prefs
                )

                safe_val = re.sub(r'[<>:"/\\|?*\s]+', "_", val)
                jpg_name = f"{stem}_{sweep_name}={safe_val}.jpg"
                rgba_to_png(rgba_tmp.read_bytes(), w, h, sweep_dir / jpg_name, rot, exif_desc)
                print(f"[{idx}/{len(values)}] {sweep_name}={val} -> {jpg_name} "
                      f"(esd4d {merge_ms:.0f} ms, post {post_ms:.0f} ms)", flush=True)

                report_items.append({
                    "value": val,
                    "file": jpg_name,
                    "status": "ok",
                    "merge_ms": round(merge_ms),
                    "post_ms": round(post_ms),
                    "exif": exif_desc,
                })
            except StepError as exc:
                print(f"[{idx}/{len(values)}] {sweep_name}={val} -> ERROR: {exc}", flush=True)
                report_items.append({
                    "value": val,
                    "file": None,
                    "status": "error",
                    "error": str(exc),
                    "is_timeout": exc.is_timeout,
                    "metrics": exc.metrics,
                })

        ok_count = sum(1 for it in report_items if it.get("status") == "ok")
        had_errors = ok_count < len(report_items)
        had_timeout = any(it.get("is_timeout") for it in report_items)
        (sweep_dir / "sweep_report.json").write_text(
            json.dumps({
                "target": args.sweep_target,
                "key": args.sweep_key,
                "name": sweep_name,
                "stem": stem,
                "camera": camera_info,
                "had_errors": had_errors,
                "had_timeout": had_timeout,
                "items": report_items,
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if not args.keep_intermediate:
            shutil.rmtree(workdir)
        print(f"sweep   : saved {ok_count}/{len(report_items)} images to {sweep_dir}", flush=True)
        if ok_count == 0:
            fail("all sweep steps failed")
        return

    # -------------------------------------------------------- NORMAL RUN --
    try:
        merge_ms, applied, noise_txt, motion_mode = run_esd4d(
            esd, workdir, cache, w, h, cfa, ref, noise_s, noise_o, frame_entries,
            args.motion, args.merge_strength, fixed_noise, esd_base_lines,
            noise_prior=noise_prior, step_timeout=step_timeout,
        )
    except StepError as exc:
        fail(str(exc))
    print(f"esd4d   : merged in {merge_ms:.0f} ms; applied noise {noise_txt}", flush=True)

    merged = np.fromfile(workdir / "merged.f16", dtype="<f2")
    if merged.size != w * h:
        fail(f"merged.f16 has {merged.size} samples, expected {w * h}")
    m32 = merged.astype(np.float32)
    print(f"merged  : range [{m32.min():.4f}, {m32.max():.4f}], mean {m32.mean():.4f}", flush=True)

    base_s = float(applied["S"]) if "S" in applied else noise_s
    base_o = float(applied["O"]) if "O" in applied else noise_o

    try:
        post_ms, post_s, post_o, post_out = run_post(
            post, workdir, cache, w, h, cfa, frames_count, base_s, base_o, args.denoise_strength,
            white_csv, matrix_csv, args.tone, effective_rot, args.sharpness, args.saturation,
            args.contrast, args.shadows, args.pref, mode="sdr", out_name="out.rgba8",
            sensor_matrix_csv=sensor_matrix_csv, step_timeout=step_timeout,
        )
    except StepError as exc:
        fail(str(exc))
    print(f"post    : {post_out}", flush=True)

    exif_desc = build_exif_description(
        frames_count, cfa, motion_mode, args.sharpness, args.saturation, args.contrast, args.shadows,
        args.denoise_strength, args.merge_strength, fixed_noise, has_gainmap,
        base_s, base_o, post_s, post_o, merge_ms, post_ms,
        esd_base_lines, args.tone, args.pref
    )

    dng_path = args.out / f"{stem}_replay.dng"
    jpg_path = args.out / f"{stem}_replay.jpg"
    if ref_dng_path:
        write_dng(dng_path, np.rint(np.clip(m32, 0, 1) * 65535).astype("<u2").reshape(h, w),
                  ref_dng_path, exif_desc)
    else:
        write_dng_from_craw(dng_path, np.rint(np.clip(m32, 0, 1) * 65535).astype("<u2").reshape(h, w),
                            cfa, neutral, camera_info, exif_desc)
    rgba_to_png((workdir / "out.rgba8").read_bytes(), w, h, jpg_path, rot, exif_desc)

    if args.gainmap:
        try:
            run_post(
                post, workdir, cache, w, h, cfa, frames_count, base_s, base_o, args.denoise_strength,
                white_csv, matrix_csv, args.tone, effective_rot, args.sharpness, args.saturation,
                args.contrast, args.shadows, args.pref, mode="gainmap", out_name="gain.rgba8",
                sensor_matrix_csv=sensor_matrix_csv, step_timeout=step_timeout,
            )
        except StepError as exc:
            fail(str(exc))
        rgba_to_png((workdir / "gain.rgba8").read_bytes(), w, h, args.out / f"{stem}_gain.png", rot)

    summary = dict(frames=frames_count, width=w, height=h, cfa=CFA_NAMES[cfa], motion=motion_mode,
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
                   has_gainmap=has_gainmap,
                   tone=args.tone,
                   camera=camera_info,
                   tunables=str(args.tunables) if args.tunables else None,
                   exif_description=exif_desc)
    (args.out / f"{stem}_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    if not args.keep_intermediate:
        shutil.rmtree(workdir)

    print(f"output  : {dng_path.name}, {jpg_path.name}"
          + (f", {stem}_gain.png" if args.gainmap else "")
          + f", {stem}_report.json", flush=True)


if __name__ == "__main__":
    main()