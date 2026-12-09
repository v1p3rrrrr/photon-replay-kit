# photon-replay-kit

> Quick path (no compilation): download the CI-built binaries from
> Actions → Artifacts and run `setup_quick.sh <artifact.zip>` — see the
> Russian README for the 10-minute walkthrough. The `install_wsl.sh` path
> below is the full local build, needed only for C++ development.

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

### Native Windows without WSL (experimental)

The CI also produces `photon-replay-binaries-windows-x64` — native
`esd4d_burst.exe` and `post_replay.exe` built with MSVC (statically linked
CRT, so no VC++ redistributable is needed; a `vulkan-1.dll` copy ships next
to each exe). The Windows job is marked `continue-on-error`: the WSL
artifact stays the primary, fully validated route, and a red Windows job
does not fail the workflow.

Usage: install Python 3 for Windows (python.org, tick "Add to PATH"), then
from the kit folder in a regular console:

```bat
python -m pip install numpy tifffile pillow
python replay_burst.py C:\Users\<you>\Downloads\IMG_xxx.zip -o out --build C:\path\to\photon-replay-binaries-windows-x64
```

Caveats:
- a Vulkan-capable GPU/driver is needed (any iGPU from ~2017 on); without
  one it only runs on mesa's lavapipe software device;
- keep paths ASCII — non-ASCII paths (e.g. a Cyrillic user name) can break
  the native exes, which receive ANSI-encoded command lines;
- the `replay_gui.py` panel also works with plain Windows Python.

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

### Settings panel instead of the console

Prefer clicking over typing flags? The kit ships a small local web panel
(Russian UI, no extra packages):

```bash
.venv/bin/python replay_gui.py
```

Then open <http://localhost:8787> in the Windows browser. It lists burst
archives found in the kit folder and in Downloads (both Windows and WSL),
shows every option as a labeled control, streams the pipeline log live,
previews the resulting JPG and prints the exact equivalent CLI command for
each run - handy as a `--help` cheat sheet. One run at a time; the results
stay in the output folder as usual.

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

The PhotonCamera checkout is a plain pinned clone carrying two small patches:
`patches/post_replay_args.patch` (gives `post_replay` the `--cfa`/`--pref`
flags; upstream hardcodes BGGR, which swaps red/blue on RGGB sensors) and
`patches/windows_port.patch` (Windows-only CMake tweak: find `python` instead
of `python3`; a no-op on Linux).
Edit the C++ under `PhotonCamera/app/src/main/cpp/`, rebuild with
`cmake --build build/esd4d --target esd4d_burst post_replay`, re-run.
Commit or stash your PhotonCamera edits before re-running `install_wsl.sh`
(it does a forced checkout and re-applies the patch). To make your changes
public, fork PhotonCamera, push your branch and update `PHOTON_SHA` in
`install_wsl.sh` and `.github/workflows/build.yml`.

## Updating to a newer PhotonCamera

The kit pins the upstream commit it was tested with
(`e6a3c22…` at the time of writing). When the app's developer pushes
pipeline changes:

1. Find the commit you want: github.com/eszdman/PhotonCamera → Commits →
   copy the **full** SHA (right-side "Copy" button on the commit).
2. Try it without editing anything:
   ```bash
   PHOTON_SHA=<full-sha> ./install_wsl.sh
   ```
   The script re-checks out, rebuilds and re-runs the self-test (ncnn stays
   cached, so this takes minutes, not the full half hour).
3. If the self-test passes and your real bursts look right, pin it
   permanently: edit the default `PHOTON_SHA` in `install_wsl.sh` **and** the
   workflow-level `env:` block at the top of `.github/workflows/build.yml`
   (both jobs inherit it from there), commit, push — CI then verifies the
   update on a clean machine too. The two kit patches must still apply on the
   new commit; if `post_replay_args.patch` stops applying, regenerate it from
   your diff.
4. If the build breaks on the new commit, run plain `./install_wsl.sh` again:
   it returns to the pinned default, you are never stuck.

## Continuous integration

`.github/workflows/build.yml` builds both binaries and runs the synthetic
test on every push; artifacts are attached to the run. On a public repo this
is free — nothing to sign up for. The `linux` job is authoritative; the
`windows` job (experimental native exe build, see above) is
`continue-on-error` and only fails visibly in its own log.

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
