# photon-replay-kit

Desktop replay testbed for [PhotonCamera](https://github.com/eszdman/PhotonCamera) burst captures.
Feed it a `burst.zip` saved by the camera app and get the merged `.dng` and the
processed `.jpg` — produced by the **real native pipeline code** (the same
Vulkan ESD4D merge and post pipeline that runs on the phone), rebuilt for
desktop Linux / WSL2. Turn the knobs, re-run, compare — no phone needed.

```
burst.zip ──► esd4d_burst ──► merged.f16 ──► post_replay ──► JPG (+ gain map)
  _f00.dng     noise estimate     normalized    AMaZE + SmartNR     sRGB
  _f01.dng     alignment          FP16 Bayer    + tone + sharpen
  ...          KernelNet merge
```

Outputs per run: `<stem>_replay.dng` (white level 65535, the stacked-raw
format the phone writes), `<stem>_replay.jpg`, optional `<stem>_gain.png`
(HDR gain map) and `<stem>_report.json` (parameters, timings, applied noise).

## Setup (Windows: WSL2)

Everything lives inside WSL2 — nothing is installed on Windows itself except
WSL and the VS Code "WSL" extension. Your existing NVIDIA driver is enough.

```powershell
wsl --install -d Ubuntu-24.04
```

Then inside WSL:

```bash
sudo apt-get install -y git
git clone <your-fork-url> photon-replay-kit   # or unzip this kit
cd photon-replay-kit
./install_wsl.sh        # ~25-40 min: toolchain, PhotonCamera (pinned), ncnn, build, self-test
```

The installer ends with a synthetic end-to-end test; when it prints
`output : ..._replay.dng, ..._replay.jpg` everything works.

> Vulkan note: inside WSL2 the NVIDIA driver exposes CUDA only, so the
> pipeline runs on the software Vulkan device (lavapipe). Identical math,
> slower wall clock — expect minutes per full-resolution burst on a typical
> CPU. Post-processing can be re-run on an existing merge in seconds.

## Getting a burst from the phone

In PhotonCamera settings enable burst archive saving, take a shot, pull the
`<name>.zip` (it sits next to the images in DCIM): `adb pull
/sdcard/DCIM/Camera/<name>.zip` or just copy it via the Files app.

## Usage

```bash
# defaults: pyramid alignment, adaptive noise, camera tone curve
.venv/bin/python replay_burst.py IMG_20261207_120000.zip -o out

# tuning session: two runs, only the merge knobs differ
.venv/bin/python replay_burst.py shot.zip -o out_a --merge-strength -1.0
.venv/bin/python replay_burst.py shot.zip -o out_b --merge-strength 0.5

# raw tunables from Tunables.hpp (see tunables_example.txt)
.venv/bin/python replay_burst.py shot.zip -o out --tunables tunables_example.txt

# denoise research: pin the noise model instead of the adaptive estimator
.venv/bin/python replay_burst.py shot.zip -o out --fixed-noise
.venv/bin/python replay_burst.py shot.zip -o out --noise 0.28 6.3

# post-only variations are cheap: reuse --keep-intermediate
.venv/bin/python replay_burst.py shot.zip -o out --keep-intermediate --tone new
```

Key options: `--motion off|pyramid|refineNet|lk`, `--tone curve|new|off`,
`--rotation 0|90|180|270`, `--cfa 0..3` (0=RGGB), `--noise-profile-occurrence`
(for archives with duplicated NoiseProfile tags), `--gainmap`, `--esd4d`/`--post`
binary overrides. `--help` lists everything.

## Known differences vs. the phone

- Frame selection is skipped: `f00` is always the reference (archives contain
  no gyro trajectories), and lens shading is unity.
- `pyramid` is the built-in aligner; the Halide aligner needs the Halide 21
  SDK — pass `-DHALIDE_ROOT=...` at cmake time and use `--motion halide`.
- The adaptive noise store (per-device memory across shots) is not replayed;
  each run estimates noise from the burst itself or uses `--noise`.
- JPEG byte-identity with the phone is not a goal (encoder differs); raw
  merges are numerically comparable.

## Developing the pipeline itself

The PhotonCamera checkout is a plain pinned clone — edit the C++ under
`PhotonCamera/app/src/main/cpp/`, rebuild with
`cmake --build build/esd4d --target esd4d_burst post_replay`, re-run. To make
your changes public, fork PhotonCamera, push your branch and update
`PHOTON_SHA` in `install_wsl.sh` and `.github/workflows/build.yml`.

## Continuous integration

`.github/workflows/build.yml` builds both binaries and runs the synthetic
test on every push; artifacts are attached to the run. On a public repo this
is free — nothing to sign up for.

### Creating the GitHub repo (first push)

`git add` / `git commit` only touch the local copy — GitHub itself creates
nothing automatically. Three ways to get the repo online:

- **VS Code**: Source Control panel → **Publish Branch**. VS Code creates the
  repo for you (name defaults to the folder name, `photon-replay-kit`; pick
  *Public* so Actions minutes are free and unlimited) and pushes.
- **Web**: github.com → New repository → name it, do **not** tick
  "Add README/.gitignore/license" (the kit already has them), then:
  `git remote add origin https://github.com/<you>/photon-replay-kit.git`
  `git branch -M main` → `git push -u origin main`
- **GitHub CLI**: `gh repo create photon-replay-kit --public --source=. --push`

### Line endings (Windows)

The `LF will be replaced by CRLF` warnings from `git add` on Windows are
harmless — but a CRLF `install_wsl.sh` would break inside WSL. The included
`.gitattributes` (`* text=auto eol=lf`) pins LF for the whole repo, which
also silences the warnings. If a script did get CRLF anyway:
`sed -i 's/\r$//' install_wsl.sh`.

## License

GPL-3.0 (see [LICENSE](LICENSE)), because the kit builds and drives
GPL-3.0 PhotonCamera native code. Original project: (c) eszdman and
PhotonCamera contributors.
