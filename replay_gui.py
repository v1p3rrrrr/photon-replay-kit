#!/usr/bin/env python3
"""Web tuning studio for PhotonCamera desktop replay.

Run: python replay_gui.py -> http://localhost:8787
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading
import time
from urllib.parse import parse_qs, urlparse
import webbrowser

from gui import KIT, UserError
from gui.presets import (
    delete_preset,
    export_phone_backup,
    import_phone_backup,
    list_presets,
    load_last_state,
    load_preset,
    save_last_state,
    save_preset,
)
from gui.runner import (
    clear_history,
    find_bursts,
    find_paired_jpg,
    get_history,
    get_history_file,
    pick_native_path,
    lock,
    open_folder,
    start_run,
    state,
    status_payload,
)
from gui.schema import get_schema

PORT = int(os.environ.get("PORT", "8787"))
STATIC_DIR = KIT / "gui" / "static"

CTYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".json": "application/json",
    ".txt": "text/plain; charset=utf-8",
    ".dng": "application/octet-stream",
}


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
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def _serve_path(self, path):
        if not path or not path.is_file():
            return self._json({"error": "not found"}, 404)
        self._send(200, path.read_bytes(), CTYPES.get(path.suffix.lower(), "application/octet-stream"))

    def _serve_static(self, rel_path):
        base = STATIC_DIR.resolve()
        path = (base / rel_path).resolve()
        if not path.is_relative_to(base):
            return self._json({"error": "not found"}, 404)
        self._serve_path(path)

    def _serve_file(self, u):
        rel = parse_qs(u.query).get("n", [""])[0]
        if not rel:
            return self._json({"error": "bad name"}, 400)
        out = state.get("out")
        if not out:
            return self._json({"error": "no run yet"}, 400)
        base = Path(out).resolve()
        path = (base / rel).resolve()
        if not path.is_relative_to(base) or path.name.startswith("."):
            return self._json({"error": "not found"}, 404)
        self._serve_path(path)

    def _serve_ref_jpg(self, u):
        burst = parse_qs(u.query).get("burst", [""])[0]
        jpg = find_paired_jpg(burst)
        if not jpg:
            return self._json({"error": "paired jpg not found"}, 404)
        self._serve_path(jpg)

    def _serve_history_file(self, u):
        run_id = parse_qs(u.query).get("id", [""])[0]
        if not run_id:
            return self._json({"error": "bad id"}, 400)
        path = get_history_file(run_id)
        if not path:
            return self._json({"error": "not found"}, 404)
        self._serve_path(path)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            return self._serve_static("index.html")
        if u.path.startswith("/static/"):
            return self._serve_static(u.path[len("/static/"):])
        if u.path == "/api/schema":
            return self._json(get_schema(force_refresh=False))
        if u.path == "/api/state":
            return self._json(load_last_state())
        if u.path == "/api/presets":
            return self._json(list_presets())
        if u.path == "/api/bursts":
            return self._json(find_bursts())
        if u.path == "/api/fs-list":
            qs = parse_qs(u.query)
            raw_path = qs.get("path", [""])[0]
            mode = qs.get("mode", ["burst"])[0]
            return self._json(list_filesystem(raw_path, mode))
        if u.path == "/api/status":
            return self._json(status_payload())
        if u.path == "/api/history":
            return self._json(get_history())
        if u.path == "/api/history/file":
            return self._serve_history_file(u)
        if u.path == "/api/ref-jpg":
            return self._serve_ref_jpg(u)
        if u.path == "/api/file":
            return self._serve_file(u)
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        try:
            form = self._read_json()
        except (ValueError, json.JSONDecodeError):
            return self._json({"ok": False, "error": "broken request body"}, 400)

        if u.path == "/api/schema/refresh":
            return self._json(get_schema(force_refresh=True))
        if u.path == "/api/state":
            save_last_state(form)
            return self._json({"ok": True})
        if u.path == "/api/presets/save":
            try:
                return self._json(save_preset(form))
            except UserError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
        if u.path == "/api/presets/load":
            try:
                return self._json({"ok": True, "preset": load_preset(form.get("name"))})
            except UserError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
        if u.path == "/api/presets/delete":
            try:
                return self._json(delete_preset(form.get("name")))
            except UserError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
        if u.path == "/api/phone/export":
            try:
                filename, data = export_phone_backup(form, get_schema(force_refresh=False))
                return self._json({"ok": True, "filename": filename, "data": data})
            except UserError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
        if u.path == "/api/phone/import":
            try:
                return self._json(import_phone_backup(form, get_schema(force_refresh=False)))
            except UserError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
        if u.path == "/api/open-folder":
            try:
                return self._json(open_folder(form.get("path")))
            except UserError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
        if u.path == "/api/pick-path":
            try:
                return self._json(pick_native_path(form.get("kind"), form.get("initial") or ""))
            except UserError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
        if u.path == "/api/history/clear":
            return self._json(clear_history())
        if u.path != "/api/run":
            return self._json({"error": "not found"}, 404)

        with lock:
            if state["running"]:
                return self._json({"ok": False, "error": "прогон уже идёт, дождитесь окончания"}, 409)
            try:
                cmd = start_run(form)
            except UserError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
        self._json({"ok": True, "cmd": cmd})


def main():
    url = f"http://localhost:{PORT}"
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"PhotonCamera Replay Studio: {url}")
    print(f"Пресеты сохраняются в: {KIT / 'presets'}")
    print("Остановить: Ctrl+C")
    threading.Thread(target=lambda: (time.sleep(0.2), webbrowser.open(url)), daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    main()