#!/usr/bin/env python3
"""Web panel for replay_burst.py: every pipeline knob as a labeled control.

Run it inside WSL next to the kit:

    .venv/bin/python replay_gui.py

then open http://localhost:8787 in the Windows browser (WSL2 forwards
localhost automatically). The panel lists burst archives it finds in the
kit folder and in Downloads (Windows and WSL), runs the pipeline, streams
the log live, shows the resulting JPG and prints the exact CLI command for
every run - so the panel doubles as a cheat sheet for the console.
Stdlib only, no extra pip packages. GPL-3.0, part of photon-replay-kit.
"""
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

KIT = Path(__file__).resolve().parent
PORT = int(os.environ.get("PORT", "8787"))

state = {"running": False, "cmd": None, "log": [], "code": None,
         "out": None, "stem": None, "started": None, "finished": None}
lock = threading.Lock()


class UserError(Exception):
    pass


# ---------------------------------------------------------------- options --

def build_argv(form):
    """Mirror replay_burst.py's argparse; returns (argv, out_dir, stem)."""
    burst = (form.get("burst") or "").strip()
    if not burst:
        default_dir = KIT / "burst"
        if default_dir.exists():
            burst = str(default_dir)
        else:
            raise UserError("burst не выбран: укажите путь или выберите из найденных")
    burst = os.path.expanduser(burst)
    burst_p = Path(burst)
    if not burst_p.exists():
        raise UserError(f"не найден файл или папка: {burst}")

    out = (form.get("out") or "").strip() or "out"
    out_dir = Path(out) if Path(out).is_absolute() else KIT / out

    argv = [sys.executable, "-u", str(KIT / "replay_burst.py"), str(burst_p),
            "-o", str(out_dir)]
    for flag, val in (("--motion", form.get("motion")), ("--tone", form.get("tone")),
                      ("--rotation", form.get("rotation")), ("--cfa", form.get("cfa"))):
        val = (val or "").strip()
        if val:
            argv += [flag, val]

    ms = (form.get("merge_strength") or "").strip()
    if ms:
        try:
            float(ms)
        except ValueError:
            raise UserError(f"--merge-strength: ожидалось число, получено {ms!r}")
        argv += ["--merge-strength", ms]

    ns = (form.get("noise_s") or "").strip()
    no = (form.get("noise_o") or "").strip()
    if ns or no:
        if not (ns and no):
            raise UserError("--noise: укажите оба значения S и O (или оба пустыми)")
        try:
            float(ns), float(no)
        except ValueError:
            raise UserError("--noise: S и O должны быть числами, например 1.3e-07 и 1.25e-03")
        argv += ["--noise", ns, no]

    npo = (form.get("noise_profile_occurrence") or "").strip()
    if npo:
        if not npo.isdigit():
            raise UserError("--noise-profile-occurrence: целое число (0 или 1)")
        argv += ["--noise-profile-occurrence", npo]

    if form.get("fixed_noise") or (ns and no):
        argv += ["--fixed-noise"]
    if form.get("gainmap"):
        argv += ["--gainmap"]
    if form.get("keep_intermediate"):
        argv += ["--keep-intermediate"]

    tun = (form.get("tunables") or "").strip()
    if tun:
        out_dir.mkdir(parents=True, exist_ok=True)
        tun_file = out_dir / "tunables_last.txt"
        tun_file.write_text(tun + "\n")
        argv += ["--tunables", str(tun_file)]

    build = (form.get("build") or "").strip()
    if build:
        argv += ["--build", build]

    stem = burst_p.name.rsplit(".zip", 1)[0] if burst_p.is_file() else burst_p.name
    return argv, out_dir, stem


def result_files(out_dir, stem):
    names = []
    for suffix in ("_replay.dng", "_replay.jpg", "_gain.png", "_report.json"):
        p = Path(out_dir) / (stem + suffix)
        if p.is_file():
            names.append(p.name)
    return names


# ------------------------------------------------------------- burst scan --

def scan_roots():
    roots = [
        ("папка burst", KIT / "burst"),
        ("папка кита", KIT),
        ("папка кита/bursts", KIT / "bursts"),
        ("Downloads (WSL)", Path.home() / "Downloads"),
    ]
    try:
        for user_dir in sorted(Path("/mnt/c/Users").glob("*")):
            dl = user_dir / "Downloads"
            if dl.is_dir():
                roots.append((f"Windows: {user_dir.name}/Downloads", dl))
    except OSError:
        pass
    return roots


def find_bursts():
    found, seen = [], set()
    for label, root in scan_roots():
        if not root.is_dir():
            continue
        # 1. Поиск zip-архивов
        try:
            zips = sorted(root.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            zips = []
        for p in zips[:30]:
            if p in seen:
                continue
            try:
                with zipfile.ZipFile(p) as zf:
                    frames = sum(1 for n in zf.namelist() if re.search(r"_f\d\d\.dng$", n, re.I))
                if frames < 2:
                    continue
                seen.add(p)
                found.append({"path": str(p), "name": p.name, "frames": frames,
                              "mb": round(p.stat().st_size / 1e6, 1), "where": label})
            except (OSError, zipfile.BadZipFile, KeyError):
                continue

        # 2. Поиск папок с кадрами напрямую (включая саму root и её подпапки)
        candidates = [root] + [d for d in root.iterdir() if d.is_dir()]
        for folder in candidates:
            if folder in seen:
                continue
            frames = list(folder.glob("*_f[0-9][0-9].dng"))
            if len(frames) >= 2:
                seen.add(folder)
                size_mb = sum(f.stat().st_size for f in frames) / 1e6
                found.append({"path": str(folder), "name": folder.name, "frames": len(frames),
                              "mb": round(size_mb, 1), "where": label})

        if len(found) >= 40:
            return found
    return found


# ----------------------------------------------------------------- runner --

def start_run(form):
    argv, out_dir, stem = build_argv(form)

    def worker():
        state.update(running=True, cmd=shlex.join(argv), log=[], code=None,
                     out=str(out_dir), stem=stem, started=time.time(), finished=None)
        try:
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            proc = subprocess.Popen(argv, cwd=KIT, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, 
                                    encoding="utf-8", errors="replace", 
                                    env=env, bufsize=1)
            for line in proc.stdout:
                state["log"].append(line)
                if len(state["log"]) > 4000:
                    state["log"] = state["log"][-2000:]
            state["code"] = proc.wait()
        except Exception as exc:  # noqa: BLE001 - surfaced to the page
            state["log"].append(f"\n[gui] {exc}\n")
            state["code"] = 1
        finally:
            state["running"] = False
            state["finished"] = time.time()

    threading.Thread(target=worker, daemon=True).start()
    return shlex.join(argv)


def status_payload():
    started, finished = state.get("started"), state.get("finished")
    elapsed = int((finished or time.time()) - started) if started else 0
    files = []
    if state.get("code") == 0 and state.get("out"):
        files = result_files(state["out"], state["stem"])
    return {"running": state["running"], "code": state["code"],
            "elapsed_s": elapsed, "log": "".join(state["log"]),
            "files": files, "cmd": state["cmd"]}


# ------------------------------------------------------------------ pages --

PAGE = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<title>PhotonCamera replay</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{color-scheme:dark}
*{box-sizing:border-box}
body{font:15px/1.45 system-ui,sans-serif;background:#12141a;color:#e6e8ee;margin:0;padding:22px}
.wrap{max-width:1000px;margin:0 auto}
h1{font-size:21px;margin:0 0 4px}
.sub{color:#9aa1b2;margin:0 0 18px;font-size:14px}
.card{background:#1b1f29;border:1px solid #2a3040;border-radius:10px;padding:16px;margin-bottom:14px}
.card h2{font-size:15px;margin:0 0 12px;color:#c7cddd;font-weight:600}
label{display:block;font-size:12.5px;color:#aab3c5;margin:0 0 4px}
input[type=text],select,textarea{width:100%;background:#12141a;color:#e6e8ee;
  border:1px solid #2a3040;border-radius:6px;padding:7px 9px;font:inherit}
textarea{font-family:ui-monospace,Consolas,monospace;min-height:96px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(215px,1fr));gap:12px}
.cell{min-width:0}
button#run{background:#2f6fed;color:#fff;border:0;border-radius:8px;
  padding:11px 30px;font-size:15.5px;cursor:pointer}
button#run:disabled{opacity:.45;cursor:default}
#status{margin-left:14px;font-size:14.5px;color:#c7cddd}
pre{background:#0d0f14;border:1px solid #2a3040;border-radius:8px;padding:12px;
  font:12.5px/1.5 ui-monospace,Consolas,monospace;white-space:pre-wrap;
  word-break:break-all;max-height:340px;overflow:auto;margin:0}
#cmd{color:#8fd18f}
img.result{max-width:100%;border-radius:8px;border:1px solid #2a3040;display:block;margin-bottom:10px}
#results a{display:block;color:#7fb0ff;margin:3px 0;font-size:14.5px}
.checks{display:flex;flex-wrap:wrap;gap:8px 22px;margin-top:12px}
.checks label{display:flex;align-items:center;gap:8px;color:#e6e8ee;font-size:13.5px;margin:0}
details{margin-top:12px}
summary{cursor:pointer;color:#aab3c5;font-size:13.5px}
.hint{font-size:12.5px;color:#7d879c;margin:6px 0 0}
code{background:#0d0f14;border:1px solid #2a3040;border-radius:5px;padding:1px 5px;
  font-family:ui-monospace,Consolas,monospace;font-size:12.5px}
</style></head><body><div class="wrap">
<h1>PhotonCamera — replay панель</h1>
<p class="sub">Полный пайплайн камеры на десктопе: merge &#8594; демозаик &#8594; шумодав &#8594; тон &#8594; JPG.
Каждый переключатель подписан своим консольным флагом.</p>

<div class="card"><h2>1. Бёрст</h2>
  <div class="cell" style="margin-bottom:12px">
    <label>Найденные архивы (обновляется при загрузке страницы)</label>
    <select id="burst_pick" size="1"></select>
  </div>
  <div class="cell">
    <label>…или путь вручную (zip-архив или папка с _fNN.dng)</label>
    <input type="text" id="burst" placeholder="/mnt/c/Users/&lt;вы&gt;/Downloads/IMG_20261207_120000.zip">
  </div>
  <div class="cell" style="margin-top:12px">
    <label>Папка результатов (внутри photon-replay-kit)</label>
    <input type="text" id="out" value="out">
  </div>
</div>

<div class="card"><h2>2. Настройки пайплайна</h2>
  <div class="grid">
    <div class="cell"><label>Выравнивание кадров — --motion</label>
      <select id="motion">
        <option value="">pyramid (как в камере)</option>
        <option value="off">off — без выравнивания</option>
        <option value="pyramid">pyramid — пирамидальное</option>
        <option value="refineNet">refineNet — нейроуточнение</option>
        <option value="lk">lk — оптический поток</option>
      </select></div>
    <div class="cell"><label>Тонмаппинг JPG — --tone</label>
      <select id="tone">
        <option value="">как в камере</option>
        <option value="curve">curve — кривая устройства</option>
        <option value="new">new — новая кривая</option>
        <option value="off">off — без тона</option>
      </select></div>
    <div class="cell"><label>Поворот выхода — --rotation</label>
      <select id="rotation">
        <option value="">не задан</option>
        <option>0</option><option>90</option><option>180</option><option>270</option>
      </select></div>
    <div class="cell"><label>CFA-паттерн — --cfa</label>
      <select id="cfa">
        <option value="">из EXIF (авто)</option>
        <option value="0">0 — RGGB</option><option value="1">1 — GRBG</option>
        <option value="2">2 — GBRG</option><option value="3">3 — BGGR</option>
      </select></div>
    <div class="cell"><label>Сила мерджа, ступени экспозиции — --merge-strength</label>
      <input type="text" id="merge_strength" placeholder="пусто = камера (-0.5); попробуйте -1.0 / 0.5"></div>
    <div class="cell"><label>Шум S (мультипликативный) — --noise</label>
      <input type="text" id="noise_s" placeholder="пусто = из EXIF; напр. 1.3e-07"></div>
    <div class="cell"><label>Шум O (аддитивный) — --noise</label>
      <input type="text" id="noise_o" placeholder="пусто = из EXIF; напр. 1.25e-03"></div>
    <div class="cell"><label>Индекс задублированного NoiseProfile — --noise-profile-occurrence</label>
      <input type="text" id="noise_profile_occurrence" placeholder="0 или 1, если тег задублирован"></div>
  </div>
  <div class="checks">
    <label><input type="checkbox" id="fixed_noise"> --fixed-noise</label>
    <label><input type="checkbox" id="gainmap"> --gainmap (HDR gain map)</label>
    <label><input type="checkbox" id="keep_intermediate"> --keep-intermediate</label>
  </div>
  <details><summary>Продвинутое: тюнаблы esd4d и каталог сборки</summary>
    <div class="cell" style="margin-top:10px">
      <label>Тюнаблы из Tunables.hpp, построчно key=value (см. tunables_example.txt)</label>
      <textarea id="tunables" placeholder="align.tileSize=256&#10;merge.kernelSigma=0.9"></textarea>
    </div>
    <div class="cell" style="margin-top:10px">
      <label>Каталог сборки — --build</label>
      <input type="text" id="build" placeholder="пусто = build/esd4d (из install_wsl.sh)">
    </div>
  </details>
</div>

<div class="card"><h2>3. Запуск</h2>
  <button id="run" onclick="runPipeline()">Прогнать пайплайн</button>
  <span id="status"></span>
  <p class="hint">Эквивалент в консоли (для повторов и скриптов):</p>
  <pre id="cmd">—</pre>
</div>

<div class="card"><h2>Журнал</h2><pre id="log">Здесь появится живой вывод: оценка шума, выравнивание, мердж, пост-обработка.</pre></div>

<div class="card"><h2>Результаты</h2>
  <div id="results"></div>
  <p class="hint">Файлы лежат в папке результатов внутри photon-replay-kit. Из Windows их видно так:
  <code>\\\\wsl$\\Ubuntu-24.04\\home\\&lt;пользователь&gt;\\photon-replay-kit\\out</code></p>
</div>

<script>
let busy = false;

function plural(n, one, few, many) {
  const m10 = n % 10, m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
  return many;
}

async function loadBursts() {
  const sel = document.getElementById('burst_pick');
  try {
    const r = await fetch('/api/bursts');
    const items = await r.json();
    sel.innerHTML = '';
    if (!items.length) {
      const o = document.createElement('option');
      o.value = ''; o.textContent = '— ничего не найдено, укажите путь вручную ниже —';
      sel.appendChild(o); return;
    }
    for (const b of items) {
      const o = document.createElement('option');
      o.value = b.path;
      o.textContent = b.name + '  —  ' + b.frames + ' ' + plural(b.frames, 'кадр', 'кадра', 'кадров')
                    + ', ' + b.mb + ' МБ  (' + b.where + ')';
      sel.appendChild(o);
    }
  } catch (e) {
    sel.innerHTML = '<option value="">— список недоступен, укажите путь вручную —</option>';
  }
}

function collect() {
  const v = id => document.getElementById(id).value.trim();
  const c = id => document.getElementById(id).checked;
  return {
    burst: v('burst') || document.getElementById('burst_pick').value,
    out: v('out'), motion: v('motion'), tone: v('tone'),
    rotation: v('rotation'), cfa: v('cfa'),
    merge_strength: v('merge_strength'),
    noise_s: v('noise_s'), noise_o: v('noise_o'),
    noise_profile_occurrence: v('noise_profile_occurrence'),
    fixed_noise: c('fixed_noise'), gainmap: c('gainmap'),
    keep_intermediate: c('keep_intermediate'),
    tunables: document.getElementById('tunables').value,
    build: v('build'),
  };
}

async function runPipeline() {
  if (busy) return;
  busy = true;
  document.getElementById('run').disabled = true;
  document.getElementById('log').textContent = '';
  document.getElementById('results').innerHTML = '';
  document.getElementById('cmd').textContent = '…';
  document.getElementById('status').textContent = '';
  let j;
  try {
    const r = await fetch('/api/run', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(collect())});
    j = await r.json();
  } catch (e) { j = {ok: false, error: String(e)}; }
  if (!j.ok) {
    document.getElementById('status').textContent = 'Ошибка: ' + j.error;
    document.getElementById('cmd').textContent = '—';
    busy = false; document.getElementById('run').disabled = false; return;
  }
  document.getElementById('cmd').textContent = j.cmd;
  poll();
}

async function poll() {
  let s;
  try { s = await (await fetch('/api/status')).json(); }
  catch (e) { setTimeout(poll, 1500); return; }
  document.getElementById('log').textContent = s.log || '(пусто)';
  const logEl = document.getElementById('log');
  logEl.textContent = s.log || '(пусто)';
  logEl.scrollTop = logEl.scrollHeight;
  const st = document.getElementById('status');
  if (s.running) {
    st.textContent = 'Идёт обработка… ' + s.elapsed_s + ' с';
    setTimeout(poll, 1000); return;
  }
  st.textContent = s.code === 0 ? 'Готово за ' + s.elapsed_s + ' с'
                                : 'Завершилось с ошибкой (код ' + s.code + ')';
  busy = false;
  document.getElementById('run').disabled = false;
  if (s.code === 0) showResults(s.files);
}

function showResults(files) {
  const box = document.getElementById('results');
  box.innerHTML = '';
  for (const f of files) {
    const url = '/api/file?n=' + encodeURIComponent(f) + '&t=' + Date.now();
    if (/\\.(jpe?g|png)$/i.test(f)) {
      const img = document.createElement('img');
      img.className = 'result'; img.src = url;
      box.appendChild(img);
    }
    const a = document.createElement('a');
    a.href = url; a.textContent = f; a.download = f;
    box.appendChild(a);
  }
  if (!files.children && !files.length) box.textContent = 'Файлы не найдены.';
}

loadBursts();
</script>
</div></body></html>
"""


# ---------------------------------------------------------------- handler --

CTYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
          ".json": "application/json", ".txt": "text/plain; charset=utf-8",
          ".dng": "application/octet-stream"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode())

    def _html(self):
        self._send(200, PAGE.encode(), "text/html; charset=utf-8")

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            return self._html()
        if u.path == "/api/bursts":
            return self._json(find_bursts())
        if u.path == "/api/status":
            return self._json(status_payload())
        if u.path == "/api/file":
            return self._serve_file(u)
        self._json({"error": "not found"}, 404)

    def _serve_file(self, u):
        name = parse_qs(u.query).get("n", [""])[0]
        if not name or name != os.path.basename(name) or name.startswith("."):
            return self._json({"error": "bad name"}, 400)
        out = state.get("out")
        if not out:
            return self._json({"error": "no run yet"}, 400)
        path = Path(out) / name
        if not path.is_file():
            return self._json({"error": "not found"}, 404)
        data = path.read_bytes()
        self._send(200, data, CTYPES.get(path.suffix.lower(), "application/octet-stream"))

    def do_POST(self):
        if urlparse(self.path).path != "/api/run":
            return self._json({"error": "not found"}, 404)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            form = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._json({"ok": False, "error": "broken request body"}, 400)
        with lock:
            if state["running"]:
                return self._json({"ok": False,
                                   "error": "прогон уже идёт, дождитесь окончания"}, 409)
            try:
                cmd = start_run(form)
            except UserError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
        self._json({"ok": True, "cmd": cmd})


def main():
    url = f"http://localhost:{PORT}"
    print(f"Панель запущена: {url}")
    print("Открой этот адрес в браузере Windows (localhost пробрасывается в WSL2 автоматически).")
    print("Остановить: Ctrl+C")
    threading.Thread(target=lambda: webbrowser.open(url), daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
