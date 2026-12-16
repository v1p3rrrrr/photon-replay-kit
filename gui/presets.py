"""Disk persistence for last UI state, named presets, and section-aware PhotonCamera backup export/import."""
from datetime import datetime
import json
import re
import time

from . import KIT, UserError

PRESETS_DIR = KIT / "presets"
LAST_STATE_FILE = PRESETS_DIR / "_last.json"
PHONE_BASE_FILE = PRESETS_DIR / "_phone_base.json"

PHONE_MAIN_SLIDER_KEYS = {
    "denoise_strength": "pref_noise_seekbar_key",
    "merge_strength":   "pref_merge_seekbar_key",
    "sharpness":        "pref_sharpness_seekbar_key",
    "saturation":       "pref_saturation_seekbar_key",
    "contrast":         "pref_contrast_seekbar_key",
    "shadows":          "pref_shadows_seekbar_key",
}

DEFAULT_PHONE_MAIN_PREFS = {
    "pref_hdrx_key": True,
    "pref_hdrx_nr_key": True,
    "pref_save_burst_dngs_key": True,
    "pref_frame_count_key": 15,
    "pref_color_method_key": "1",
    "pref_cfa_key": "-1",
}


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
        "FAVORITES": payload.get("FAVORITES") or [],
        "UI": payload.get("UI") or {},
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


def field_backup_key(field):
    if field.get("target") == "esd4d":
        return f"ESD4D.{field['name']}"
    return f"{field['group']}.{field['name']}"


def load_phone_base():
    if PHONE_BASE_FILE.is_file():
        try:
            data = json.loads(PHONE_BASE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def export_phone_backup(payload, schema):
    """Build a PhotonCamera PCAM_BKP_*.json containing only the user-selected sections."""
    values = payload.get("VALUES") or {}
    base = payload.get("BASE") or {}
    sections = set(payload.get("sections") or ["tunable"])
    valid_sections = sections & {"tunable", "settings", "per_lens", "noise_model"}
    if not valid_sections:
        raise UserError("выберите хотя бы одну секцию для экспорта (Tunable, Settings, Per-lens или Noise)")

    raw_name = (payload.get("name") or "").strip()
    safe_tag = re.sub(r"[^A-Za-z0-9_]+", "_", raw_name).strip("_")
    if not safe_tag:
        safe_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = safe_tag if safe_tag.startswith("PCAM_BKP_") else f"PCAM_BKP_{safe_tag}"
    if not filename.endswith(".json"):
        filename += ".json"

    phone_base = load_phone_base()

    slider_defaults = {s["id"]: float(s["default"]) for s in (schema.get("main_sliders") or [])}
    slider_floats = {}
    for s_id, android_key in PHONE_MAIN_SLIDER_KEYS.items():
        raw_v = base.get(s_id)
        try:
            f_val = float(raw_v) if raw_v is not None and str(raw_v).strip() != "" else slider_defaults.get(s_id, 0.0)
        except ValueError:
            f_val = slider_defaults.get(s_id, 0.0)
        slider_floats[android_key] = round(f_val, 4)

    export_data = {}

    if "settings" in valid_sections:
        main_prefs = dict(DEFAULT_PHONE_MAIN_PREFS)
        if isinstance(phone_base.get("main_preferences"), dict):
            main_prefs.update(phone_base["main_preferences"])
        main_prefs.update(slider_floats)
        export_data["main_preferences"] = main_prefs

    if "per_lens" in valid_sections:
        if isinstance(phone_base.get("per_lens_settings"), list) and phone_base["per_lens_settings"]:
            lenses = []
            for lens in phone_base["per_lens_settings"]:
                if isinstance(lens, dict) and isinstance(lens.get("settings"), dict):
                    updated_settings = dict(lens["settings"])
                    updated_settings.update(slider_floats)
                    lenses.append({"id": lens.get("id", "0"), "settings": updated_settings})
                else:
                    lenses.append(lens)
            export_data["per_lens_settings"] = lenses
        else:
            lens0 = dict(DEFAULT_PHONE_MAIN_PREFS)
            lens0.update(slider_floats)
            export_data["per_lens_settings"] = [{"id": "0", "settings": lens0}]

    if "noise_model" in valid_sections:
        export_data["adaptive_noise_model"] = phone_base.get("adaptive_noise_model") or []

    export_data["metadata"] = {
        "version": "2.3",
        "format": "json",
        "timestamp": str(int(time.time() * 1000)),
    }

    if "tunable" in valid_sections:
        tunable_out = {}
        if isinstance(phone_base.get("tunable_settings"), dict):
            for k, v in phone_base["tunable_settings"].items():
                if str(k).startswith("_"):
                    tunable_out[k] = v

        for f in schema.get("fields") or []:
            ftype = f.get("type")
            if ftype == "FILE":
                continue
            bkey = field_backup_key(f)
            fkey = f["key"]
            if bkey == "ESD4D.alignerSelect" and fkey not in values:
                motion = base.get("motion")
                raw_val = motion if motion in ("halide", "flownet", "off") else f.get("default")
            elif fkey in values:
                raw_val = values[fkey]
            else:
                raw_val = f.get("default")

            if ftype == "CHOICE":
                tunable_out[bkey] = str(raw_val)
            elif ftype == "BOOLEAN":
                is_true = raw_val is True or str(raw_val).lower() in ("true", "1")
                tunable_out[bkey] = 1 if is_true else 0
            elif ftype == "INTEGER":
                tunable_out[bkey] = int(round(float(raw_val)))
            elif ftype == "DECIMAL":
                tunable_out[bkey] = round(float(raw_val), 6)

        export_data["tunable_settings"] = tunable_out

    return filename, export_data


def import_phone_backup(payload, schema):
    """Import only the sections present in a PhotonCamera PCAM_BKP_*.json backup."""
    backup = payload.get("backup")
    if not isinstance(backup, dict):
        raise UserError("некорректный JSON-файл бэкапа PhotonCamera")

    known_sections = ("tunable_settings", "main_preferences", "per_lens_settings", "adaptive_noise_model")
    present_sections = [s for s in known_sections if s in backup]
    if not present_sections:
        raise UserError("в JSON не найдены секции PhotonCamera (tunable_settings, main_preferences, per_lens_settings)")

    # Merge only the present sections into _phone_base.json without wiping other stored sections
    phone_base = load_phone_base()
    for sec in (*known_sections, "cameras_preferences", "devices_preferences", "metadata"):
        if sec in backup:
            phone_base[sec] = backup[sec]
    PRESETS_DIR.mkdir(parents=True, exist_ok=True)
    PHONE_BASE_FILE.write_text(json.dumps(phone_base, ensure_ascii=False, indent=2), encoding="utf-8")

    has_main = ("main_preferences" in backup) or ("per_lens_settings" in backup)
    has_tunables = isinstance(backup.get("tunable_settings"), dict)

    new_base = {}
    imported_main = 0
    if has_main:
        main_src = {}
        if isinstance(backup.get("main_preferences"), dict):
            main_src.update(backup["main_preferences"])
        if isinstance(backup.get("per_lens_settings"), list) and backup["per_lens_settings"]:
            first_lens = backup["per_lens_settings"][0]
            if isinstance(first_lens, dict) and isinstance(first_lens.get("settings"), dict):
                main_src.update(first_lens["settings"])

        for s_id, android_key in PHONE_MAIN_SLIDER_KEYS.items():
            if android_key in main_src:
                try:
                    new_base[s_id] = round(float(main_src[android_key]), 6)
                    imported_main += 1
                except (ValueError, TypeError):
                    pass

    new_values = None
    imported_tunables = 0
    if has_tunables:
        new_values = {}
        by_bkey = {}
        for f in schema.get("fields") or []:
            by_bkey[field_backup_key(f)] = f
            by_bkey[f["key"]] = f

        for bkey, raw_val in backup["tunable_settings"].items():
            if raw_val is None or str(bkey).startswith("_"):
                continue
            f = by_bkey.get(bkey)
            if not f or f.get("type") == "FILE":
                continue
            ftype = f["type"]
            try:
                if ftype == "BOOLEAN":
                    if isinstance(raw_val, bool):
                        val = raw_val
                    elif isinstance(raw_val, (int, float)):
                        val = (raw_val != 0)
                    else:
                        val = str(raw_val).strip().lower() in ("true", "1")
                    is_def = (val == bool(f.get("default")))
                elif ftype == "INTEGER":
                    val = int(round(float(raw_val)))
                    is_def = (val == int(f.get("default", 0)))
                elif ftype == "DECIMAL":
                    val = round(float(raw_val), 6)
                    is_def = (abs(val - float(f.get("default", 0.0))) < 1e-6)
                elif ftype == "CHOICE":
                    val = str(raw_val)
                    if bkey == "ESD4D.alignerSelect" and val in ("halide", "flownet", "off"):
                        new_base["motion"] = val
                    is_def = (val == str(f.get("default", "")))
                else:
                    continue
            except (ValueError, TypeError):
                continue

            imported_tunables += 1
            if not is_def:
                new_values[f["key"]] = val

    return {
        "ok": True,
        "has_main": has_main,
        "has_tunables": has_tunables,
        "VALUES": new_values,
        "BASE": new_base,
        "imported_main": imported_main,
        "imported_tunables": imported_tunables,
        "sections": present_sections,
    }