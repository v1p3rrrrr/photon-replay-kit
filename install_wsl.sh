#!/usr/bin/env bash
# FULL LOCAL BUILD of the PhotonCamera desktop replay kit (Ubuntu/WSL2):
#   build/esd4d/esd4d_burst              - Vulkan burst merge
#   build/esd4d/postpipeline/post_replay - Vulkan post pipeline (JPG path)
# For everyday use you do NOT need this script - grab the prebuilt binaries
# from GitHub Actions (Artifacts) and run setup_quick.sh instead (~5 min).
# This script is for developing the C++ pipeline, or when no artifact exists.
set -euo pipefail
cd "$(dirname "$0")"

# Pinned upstream commits. Override for one run to try a newer PhotonCamera:
#   PHOTON_SHA=<full-sha> ./install_wsl.sh
# (re-runnning is safe: it re-checkouts and rebuilds; ncnn stays cached).
# To pin a new version permanently, edit the default value AND the same
# variable in .github/workflows/build.yml, then commit.
PHOTON_SHA="${PHOTON_SHA:-e6a3c22600b7233ae1bae2a4a549bbc45d7be48d}"   # PhotonCamera, tested
NCNN_SHA="${NCNN_SHA:-66836942c4818fc3e13223d329dd9b4642604486}"       # Tencent/ncnn, CPU build

echo "== [1/5] System packages =="
if ! grep -qi microsoft /proc/version 2>/dev/null; then
  echo "note: this does not look like WSL2; a normal Ubuntu/Debian works too."
fi
sudo apt-get update -y
sudo apt-get install -y build-essential cmake ninja-build git clang python3 python3-venv \
  glslc glslang-tools spirv-tools libvulkan-dev mesa-vulkan-drivers vulkan-tools \
  libomp-19-dev 2>/dev/null || sudo apt-get install -y libomp-dev
command -v cmake >/dev/null || { echo "cmake missing"; exit 1; }
command -v glslc >/dev/null || { echo "glslc missing (package 'glslc')"; exit 1; }
command -v spirv-val >/dev/null || { echo "spirv-tools missing"; exit 1; }

echo "== [2/5] PhotonCamera sources (pinned + desktop patch) =="
if [ ! -d PhotonCamera/.git ]; then
  git clone https://github.com/eszdman/PhotonCamera
fi
git -C PhotonCamera fetch --all --quiet || true
# -f discards local edits (including the patch below), so re-runs are clean;
# commit or stash your own PhotonCamera changes before re-running.
git -C PhotonCamera checkout -q -f "$PHOTON_SHA"
# Desktop patch for post_replay: upstream hardcodes the BGGR bayer pattern,
# which swaps red/blue in JPGs from RGGB sensors. Adds --cfa and --pref.
# IMPORTANT: the patch lives in THIS kit (kit root), not inside the
# PhotonCamera clone. With `-C PhotonCamera` git resolves a relative path
# inside the clone, so pass an absolute path.
git -C PhotonCamera apply "$(pwd)/patches/post_replay_args.patch"

echo "== [3/5] ncnn (CPU) =="
mkdir -p deps
if [ ! -d deps/ncnn-src/.git ]; then
  git clone --filter=blob:none https://github.com/Tencent/ncnn deps/ncnn-src
fi
git -C deps/ncnn-src checkout -q "$NCNN_SHA"
if [ ! -f deps/ncnn/lib/libncnn.a ]; then
  cmake -S deps/ncnn-src -B deps/ncnn-src/build -DCMAKE_BUILD_TYPE=Release \
    -DNCNN_VULKAN=OFF -DNCNN_BUILD_TOOLS=OFF -DNCNN_BUILD_EXAMPLES=OFF -DNCNN_BUILD_BENCHMARK=OFF
  cmake --build deps/ncnn-src/build -j"$(nproc)"
  cmake --install deps/ncnn-src/build --prefix "$(pwd)/deps/ncnn"
fi

echo "== [4/5] Pipeline tools (esd4d_burst + post_replay) =="
# -G Ninja is not cosmetic: with the default Makefiles generator the same
# .spv shader rule lands in several consumers' build.make files and a
# parallel build races on it ("Generating warp_floor.spv" twice, rename
# fails). Ninja keeps one rule per output, so parallelism is safe.
cmake -S PhotonCamera/app/src/main/cpp/esd4d -B build/esd4d -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ \
  -DCMAKE_PREFIX_PATH="$(pwd)/deps/ncnn"
cmake --build build/esd4d --target esd4d_burst post_replay --parallel "$(nproc)"
test -x build/esd4d/esd4d_burst && test -x build/esd4d/postpipeline/post_replay

echo "== [5/5] Python + synthetic end-to-end test =="
python3 -m venv .venv
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet numpy tifffile pillow
echo "Vulkan device in use:"
vulkaninfo --summary 2>/dev/null | grep -A2 deviceName | head -4 || true
.venv/bin/python make_test_burst.py /tmp/kit_install_test.zip --width 320 --height 240 --frames 4
.venv/bin/python replay_burst.py /tmp/kit_install_test.zip -o /tmp --build build/esd4d --gainmap
rm -f /tmp/kit_install_test.zip /tmp/kit_install_test_*

echo
echo "DONE. Real bursts:"
echo "  .venv/bin/python replay_burst.py /mnt/c/Users/<you>/Downloads/IMG_..._burst.zip -o out"
echo "Vulkan note: inside WSL2 the NVIDIA driver exposes CUDA only; the pipeline"
echo "runs on the software lavapipe device (slow but identical math)."
