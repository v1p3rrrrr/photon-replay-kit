#!/usr/bin/env python3
"""Generate a synthetic burst.zip in the exact format the camera app saves.

The archive contains <stem>_f00.dng ... <stem>_fNN.dng 16-bit CFA frames with
all the metadata the replay needs: per-channel BlackLevel, WhiteLevel,
CFAPattern, a 6-value NoiseProfile (R/G/B, single-frame, raw DN units),
ISOSpeedRatings, ColorMatrix1/AsShotNeutral and layerMpy inside
ImageDescription. One frame is a half-exposure layer, like the real
exposure-bracketed capture.

Usage: make_test_burst.py [output.zip] [--width 640] [--height 480] [--frames 6]
"""
import argparse
import io
import zipfile
from fractions import Fraction
from pathlib import Path

import numpy as np
import tifffile

WHITE = 1023.0
BLACK = [64.0, 62.0, 60.0, 63.0]  # R, Gr, Gb, B
ISO = 3200
# Realistic ISO 3200 10-bit sensor model, raw DN: var(x) = S*x + O
NOISE_RGB = [(0.28, 6.5), (0.24, 5.2), (0.31, 7.1)]  # per R/G/B


def scene(x, y, w, h):
    s = 160.0
    s += 420.0 * np.exp(-((x - 0.32 * w) ** 2 + (y - 0.4 * h) ** 2) / (0.012 * w * h))
    s += 260.0 * np.exp(-((x - 0.72 * w) ** 2 + (y - 0.25 * h) ** 2) / (0.006 * w * h))
    s += 120.0 * (x / w)
    s += 100.0 * np.tanh((y - 0.68 * h) / 5.0)
    s += 40.0 * (np.sin(x * 0.8) * 0.5 + 0.5) * (np.sin(y * 0.6) * 0.5 + 0.5)
    return s


def frame(w, h, shift, exposure, seed):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w]
    sig = scene(xx + shift[0], yy + shift[1], w, h) * exposure
    gain = np.array([1.00, 1.16, 1.14, 0.82])[(yy % 2) * 2 + (xx % 2)]
    black = np.array(BLACK)[(yy % 2) * 2 + (xx % 2)]
    raw = black + sig * gain
    noise = np.array(NOISE_RGB + NOISE_RGB[1:2])[(yy % 2) * 2 + (xx % 2)]  # R,Gr,Gb,B per site
    s_dn, o_dn = noise[..., 0], noise[..., 1]
    sigma = np.sqrt(s_dn * raw + o_dn)
    return np.clip(np.rint(raw + rng.normal(0, sigma)), 0, WHITE).astype("<u2")


def write_dng(path, pixels, layer_mpy, timestamp):
    # 6-value NoiseProfile in the app's order: S/O for R, G, B (single frame, DN)
    profile = [v for pair in NOISE_RGB for v in pair]
    description = f"PhotonCamera synthetic burst;timestamp={timestamp};layerMpy={layer_mpy}"
    # Typical D65 color matrix and neutral gains, as the camera app writes them.
    # RATIONAL/SRATIONAL extratags take flat numerator/denominator integer pairs.
    def rationals(values):
        flat = []
        for v in values:
            f = Fraction(v).limit_denominator(100000)
            flat += [f.numerator, f.denominator]
        return tuple(flat)

    color_matrix = rationals((0.4325, 0.2417, -0.0525, -0.1826, 1.1279, 0.0546, -0.0305, 0.1256, 0.5633))
    as_shot_neutral = rationals((1.11, 0.86, 0.88, 1.22))
    tifffile.imwrite(path, pixels, photometric=32803, metadata=None,
                     extratags=[
                         (33421, 3, 2, (2, 2), False),                    # CFARepeatPatternDim
                         (33422, 1, 4, bytes([0, 1, 1, 2]), False),       # CFAPattern RGGB
                         (50706, 1, 4, b"\x01\x04\x00\x00", False),       # DNGVersion
                         (50707, 1, 4, b"\x01\x03\x00\x00", False),       # DNGBackwardVersion
                         (50714, 4, 4, tuple(int(b) for b in BLACK), False),  # BlackLevel
                         (50717, 4, 1, int(WHITE), False),                # WhiteLevel
                         (51041, 12, 6, tuple(profile), False),           # NoiseProfile
                         (34855, 3, 1, ISO, False),                       # ISOSpeedRatings
                         (50721, 10, 9, color_matrix, False),            # ColorMatrix1 (SRATIONAL)
                         (50728, 5, 4, as_shot_neutral, False),          # AsShotNeutral (RATIONAL)
                         (270, 2, len(description) + 1, description, False),  # ImageDescription
                     ])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("output", nargs="?", type=Path, default=Path("test_burst.zip"))
    p.add_argument("--width", type=int, default=640)
    p.add_argument("--height", type=int, default=480)
    p.add_argument("--frames", type=int, default=6)
    a = p.parse_args()
    w, h, n = a.width, a.height, a.frames
    stem = a.output.name.rsplit(".zip", 1)[0]
    shifts = [(0, 0), (2, 1), (-1, 2), (3, -2), (-2, -1), (1, 3), (-3, 1), (2, -3)]
    timestamp = 1765000000
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for i in range(n):
            exposure = 0.5 if i == n - 1 else 1.0  # last frame: half-exposure layer
            pixels = frame(w, h, shifts[i % len(shifts)], exposure, seed=1000 + i)
            name = f"{stem}_f{i:02d}.dng"
            dng = io.BytesIO()
            write_dng(dng, pixels, 1.0 if exposure == 1.0 else 2.0, timestamp + i * 33)
            zf.writestr(name, dng.getvalue())
            print(f"{name}: shift={shifts[i % len(shifts)]} exposure={exposure} mean={pixels.mean():.1f}")
    a.output.write_bytes(buf.getvalue())
    print(f"wrote {a.output} ({a.output.stat().st_size / 1e6:.1f} MB, {n} frames {w}x{h})")


if __name__ == "__main__":
    main()
