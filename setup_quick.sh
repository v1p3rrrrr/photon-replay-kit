#!/usr/bin/env bash
# Fast path: use the prebuilt binaries from GitHub Actions instead of
# compiling (~5 minutes total). The full local build is install_wsl.sh.
#
# Usage (from the kit folder inside WSL):
#   ./setup_quick.sh /mnt/c/Users/<you>/Downloads/photon-replay-binaries-linux-x64.zip
#
# The argument is the artifact zip downloaded from GitHub: your repo ->
# Actions -> the latest green "build-binaries" run -> Artifacts section.
# Re-running is safe. GPL-3.0, part of photon-replay-kit.
set -euo pipefail
cd "$(dirname "$0")"

ARTIFACT="${1:-}"
# Accept Windows-style paths pasted from Explorer (C:\Users\... -> /mnt/c/...)
if [ -n "$ARTIFACT" ] && command -v wslpath >/dev/null 2>&1; then
  case "$ARTIFACT" in
    [A-Za-z]:[\\/]*) ARTIFACT=$(wslpath -u "$ARTIFACT");;
  esac
fi

echo "== [1/4] Binaries =="
if [ -n "$ARTIFACT" ]; then
  # An explicitly given artifact always (re)installs the binaries - use this
  # to refresh them after a kit update.
  if [ ! -f "$ARTIFACT" ]; then
    echo "Файл не найден: $ARTIFACT"
    exit 1
  fi
  tmp=$(mktemp -d)
  unzip -q -o "$ARTIFACT" -d "$tmp"
  e_burst=$(find "$tmp" -type f -name esd4d_burst | head -n1)
  e_post=$(find "$tmp" -type f -name post_replay | head -n1)
  [ -n "$e_burst" ] && [ -n "$e_post" ] || { echo "В архиве нет esd4d_burst/post_replay"; exit 1; }
  install -Dm755 "$e_burst" build/esd4d/esd4d_burst
  install -Dm755 "$e_post" build/esd4d/postpipeline/post_replay
  rm -rf "$tmp"
elif [ ! -x build/esd4d/esd4d_burst ] || [ ! -x build/esd4d/postpipeline/post_replay ]; then
  echo "Не найдено build/esd4d/esd4d_burst."
  echo "Скачай готовые бинарники: GitHub -> Actions -> зелёный запуск build-binaries"
  echo "-> Artifacts -> photon-replay-binaries-linux-x64 (zip), затем запусти:"
  echo "  ./setup_quick.sh /mnt/c/Users/<имя>/Downloads/photon-replay-binaries-linux-x64.zip"
  exit 1
fi
echo "ок: build/esd4d/esd4d_burst, postpipeline/post_replay"

echo "== [2/4] System packages (Vulkan runtime, lavapipe, Python) =="
PKGS=(python3 python3-venv unzip libvulkan1 mesa-vulkan-drivers)
if ! dpkg -s libomp5-18 >/dev/null 2>&1 && ! dpkg -s libomp5-19 >/dev/null 2>&1; then
  PKGS+=(libomp5-18)
fi
MISSING=()
for p in "${PKGS[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || MISSING+=("$p"); done
if [ "${#MISSING[@]}" -gt 0 ]; then
  sudo apt-get install -y "${MISSING[@]}" || sudo apt-get install -y "${MISSING[@]/libomp5-18/libomp5}"
fi
echo "ок"

echo "== [3/4] Python environment =="
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
  .venv/bin/pip install --quiet --upgrade pip
fi
.venv/bin/pip install --quiet numpy tifffile pillow
echo "ок"

echo "== [4/4] Self-test (synthetic burst, ~30 секунд) =="
.venv/bin/python make_test_burst.py /tmp/kit_quick_test.zip --width 320 --height 240 --frames 4 >/dev/null
.venv/bin/python replay_burst.py /tmp/kit_quick_test.zip -o /tmp --build build/esd4d --motion off >/dev/null
rm -f /tmp/kit_quick_test.zip /tmp/kit_quick_test_*
echo "ок: пайплайн работает"

echo
echo "ГОТОВО. Дальше:"
echo "  .venv/bin/python replay_gui.py                       # панель: http://localhost:8787"
echo "  .venv/bin/python replay_burst.py <путь>/shot.zip -o out   # консоль"
