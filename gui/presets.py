"""Disk persistence for last UI state and named presets inside presets/."""
from datetime import datetime
import json
import re

from . import KIT, UserError

PRESETS_DIR = KIT / "presets"
LAST_STATE_FILE = PRESETS_DIR / "_last.json"


def sanitize_preset_name(name):
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", (name or "")).strip()
    cleaned = cleaned.lstrip("._")
    if not cleaned or cleaned.lower() == "last":
        raise UserError("укажите корректное имя пресета (без служебных символов)")
    return cleaned


def load_last_state():
    if LAST_STATE_FILE.is_file():
        try:
            return json.loads(LAST_STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_last_state(payload):
    PRESETS_DIR.mkdir(parents=True, exist_ok=True)
    data = {
        "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "VALUES": payload.get("VALUES") or {},
        "BASE": payload.get("BASE") or {},
        "activeTab": payload.get("activeTab") or "__io__",
    }
    LAST_STATE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def list_presets():
    if not PRESETS_DIR.is_dir():
        return []
    items = []
    for p in sorted(PRESETS_DIR.glob("*.json"), key=lambda x: x.name.lower()):
        if p.name.startswith("_") or p.name.startswith("."):
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            items.append({
                "name": data.get("name") or p.stem,
                "saved_at": data.get("saved_at") or "",
                "changes": len(data.get("VALUES") or {}),
            })
        except Exception:
            continue
    return items


def save_preset(payload):
    name = sanitize_preset_name(payload.get("name"))
    PRESETS_DIR.mkdir(parents=True, exist_ok=True)
    path = PRESETS_DIR / f"{name}.json"
    data = {
        "name": name,
        "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sha": payload.get("sha") or "",
        "VALUES": payload.get("VALUES") or {},
        "BASE": payload.get("BASE") or {},
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "name": name}


def load_preset(name):
    safe = sanitize_preset_name(name)
    path = PRESETS_DIR / f"{safe}.json"
    if not path.is_file():
        raise UserError(f"пресет не найден: {safe}")
    return json.loads(path.read_text(encoding="utf-8"))


def delete_preset(name):
    safe = sanitize_preset_name(name)
    path = PRESETS_DIR / f"{safe}.json"
    if path.is_file():
        path.unlink()
    return {"ok": True}