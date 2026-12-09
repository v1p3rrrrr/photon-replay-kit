#!/usr/bin/env python3
import subprocess
from pathlib import Path
import tifffile
import numpy as np

# 1. Проверяем, что выводит сам post_replay при вызове с --help или без параметров
post_exe = Path("build/esd4d/postpipeline/post_replay.exe")
if not post_exe.exists():
    print(f"[-] Не найден {post_exe}")
    exit(1)

print("=== [1] Справка post_replay.exe ===")
res = subprocess.run([str(post_exe)], capture_output=True, text=True)
print(res.stderr or res.stdout)

# 2. Проверяем файл merged.f16 из последней папки out/*_work
workdirs = sorted(Path("out").glob("*_work"))
if not workdirs:
    print("[-] Нет папки out/*_work для анализа.")
    exit(1)

workdir = workdirs[-1]
f16_path = workdir / "merged.f16"
manifest_path = workdir / "manifest.txt"

print(f"\n=== [2] Анализ манифеста: {manifest_path} ===")
if manifest_path.exists():
    print(manifest_path.read_text().splitlines()[0])  # первая строка с параметрами

print(f"\n=== [3] Статистика merged.f16 ===")
if f16_path.exists():
    data = np.fromfile(f16_path, dtype="<f2")
    print(f"Размер: {data.size} сэмплов")
    print(f"Min: {data.min():.5f}, Max: {data.max():.5f}, Mean: {data.mean():.5f}")
    
    # Замер по подрешеткам 2x2 в merged.f16 (3000x4000)
    img = data.reshape((3000, 4000))
    print(f"merged.f16 [0,0]={img[0::2, 0::2].mean():.5f}")
    print(f"merged.f16 [0,1]={img[0::2, 1::2].mean():.5f}")
    print(f"merged.f16 [1,0]={img[1::2, 0::2].mean():.5f}")
    print(f"merged.f16 [1,1]={img[1::2, 1::2].mean():.5f}")