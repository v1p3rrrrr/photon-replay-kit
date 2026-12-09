#!/usr/bin/env python3
"""Полная диагностика метаданных DNG и объединенного кадра."""
import re
from pathlib import Path
import numpy as np
import tifffile

BURST_DIR = Path("burst")

# 1. Ищем первый DNG кадр
dng_files = sorted(BURST_DIR.glob("*_f00.dng"))
if not dng_files:
    dng_files = sorted(BURST_DIR.glob("*.dng"))
if not dng_files:
    # Проверим папку в корне, если кадры распакованы туда
    for d in Path(".").iterdir():
        if d.is_dir() and "burst" in d.name.lower():
            dng_files = sorted(d.glob("*_f00.dng"))
            if dng_files:
                break

if not dng_files:
    print("[-] Не найден DNG-файл кадра для анализа.")
    exit(1)

ref_dng = dng_files[0]
print(f"=== [1] Анализ исходного DNG: {ref_dng.name} ===")

with tifffile.TiffFile(ref_dng) as tf:
    page = tf.pages[0]
    tags = {t.code: t.value for t in page.tags.values()}

    def get_tag(code, name):
        val = tags.get(code)
        print(f"  {name} (тег {code}): {val}")
        return val

    black = get_tag(50714, "BlackLevel")
    white = get_tag(50717, "WhiteLevel")
    cfa_rep = get_tag(33421, "CFARepeatPatternDim")
    cfa_pat = get_tag(33422, "CFAPattern")
    neutral = get_tag(50728, "AsShotNeutral")
    cmatrix = get_tag(50721, "ColorMatrix1")
    iso = get_tag(34855, "ISOSpeedRatings")

    raw = tf.asarray()
    print(f"  Размер RAW матрицы: {raw.shape}, тип: {raw.dtype}")
    print(f"  Сырые значения пикселей: min={raw.min()}, max={raw.max()}, mean={raw.mean():.2f}")

    # Оценка среднего значения по 4 каналам 2x2
    c00 = raw[0::2, 0::2].mean()
    c01 = raw[0::2, 1::2].mean()
    c10 = raw[1::2, 0::2].mean()
    c11 = raw[1::2, 1::2].mean()
    print(f"  Среднее по подрешеткам 2x2: [0,0]={c00:.1f}, [0,1]={c01:.1f}, [1,0]={c10:.1f}, [1,1]={c11:.1f}")

# 2. Проверка merged.f16 (если он остался после прошлого прогона)
work_dirs = sorted(Path("out").glob("*_work")) if Path("out").exists() else []
if work_dirs:
    workdir = work_dirs[-1]
    f16_path = workdir / "merged.f16"
    if f16_path.exists():
        print(f"\n=== [2] Анализ merged.f16 из {workdir.name} ===")
        # Читаем как float16
        m_f16 = np.fromfile(f16_path, dtype=np.float16)
        print(f"  Размер файла: {f16_path.stat().st_size} байт ({m_f16.size} элементов)")
        print(f"  Как float16: min={m_f16.min():.5f}, max={m_f16.max():.5f}, mean={m_f16.mean():.5f}")
        
        # Читаем как uint16 (как читает post_replay)
        m_u16 = np.fromfile(f16_path, dtype=np.uint16)
        print(f"  Как uint16:  min={m_u16.min()}, max={m_u16.max()}, mean={m_u16.mean():.1f}")
        
        # Первые 8 значений в обеих интерпретациях
        print(f"  Первые 8 значений (float16): {m_f16[:8]}")
        print(f"  Первые 8 значений (uint16):  {m_u16[:8]}")