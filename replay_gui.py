#!/usr/bin/env python3
"""Web tuning studio for PhotonCamera desktop replay (zero-hardcode dynamic schema + disk presets).

Automatically discovers all main HDRX sliders (from preferences.xml + default_prefs.xml)
and all ESD4D / PostPipeline tunables (from C++ node declarations) in PhotonCamera
at the PHOTON_SHA pinned in .github/workflows/build.yml, caching the schema in
build/esd4d/tunables_schema.json.

Persists last state and named presets on disk inside presets/.
Run: python replay_gui.py -> http://localhost:8787
"""
import ast
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

KIT = Path(__file__).resolve().parent
PORT = int(os.environ.get("PORT", "8787"))
SCHEMA_CACHE = KIT / "build" / "esd4d" / "tunables_schema.json"
PRESETS_DIR = KIT / "presets"
LAST_STATE_FILE = PRESETS_DIR / "_last.json"

# Mapping of Android preference keys in preferences.xml to replay_burst.py CLI flags
MAIN_SLIDER_SPECS = [
    ("@string/pref_noise_seekbar_key",      "denoise_strength", "--denoise-strength", "POST",  "Сила шумоподавления", -6.0, 4.0, 0.1,  0.0),
    ("@string/pref_merge_seekbar_key",      "merge_strength",   "--merge-strength",   "ESD4D", "Сила слияния шума",   -4.0, 8.0, 0.1,  0.0),
    ("@string/pref_sharpness_seekbar_key",  "sharpness",        "--sharpness",        "POST",  "Резкость",            -0.2, 1.0, 0.05, 0.20),
    ("@string/pref_saturation_seekbar_key", "saturation",       "--saturation",       "POST",  "Насыщенность",         0.0, 3.0, 0.1,  1.0),
    ("@string/pref_contrast_seekbar_key",   "contrast",         "--contrast",         "POST",  "Контраст",             0.0, 3.0, 0.1,  0.0),
    ("@string/pref_shadows_seekbar_key",    "shadows",          "--shadows",          "POST",  "Тени",                -1.0, 2.0, 0.1,  0.0),
]

state = {
    "running": False, "cmd": None, "log": [], "code": None,
    "out": None, "stem": None, "started": None, "finished": None,
}
lock = threading.Lock()


class UserError(Exception):
    pass


# ------------------------------------------------------ disk presets & state --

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


# ----------------------------------------------- dynamic C++ & XML parser --

def default_main_sliders():
    return [
        {
            "xml_key": xml_k, "id": field_id, "flag": flag, "target": target,
            "title_ru": title_ru, "title_en": field_id,
            "min": low, "max": high, "step": step, "default": def_val,
        }
        for xml_k, field_id, flag, target, title_ru, low, high, step, def_val in MAIN_SLIDER_SPECS
    ]


def parse_main_sliders_from_xml(prefs_xml, defaults_xml, strings_xml=""):
    """Auto-discover main screen sliders from preferences.xml + default_prefs.xml + strings.xml."""
    res_map = {}
    for xml_text in (defaults_xml, strings_xml):
        if not xml_text:
            continue
        try:
            root = ET.fromstring(xml_text)
            for child in root:
                name = child.attrib.get("name")
                if name and child.text is not None:
                    res_map[f"@{child.tag}/{name}"] = child.text.strip()
        except Exception:
            pass

    by_xml_key = {spec[0]: spec for spec in MAIN_SLIDER_SPECS}
    discovered = {}
    if prefs_xml:
        try:
            root = ET.fromstring(prefs_xml)
            ns_a = "{http://schemas.android.com/apk/res/android}"
            ns_app = "{http://schemas.android.com/apk/res-auto}"
            for elem in root.iter():
                k = elem.attrib.get(f"{ns_a}key") or ""
                if k not in by_xml_key:
                    continue
                xml_k, field_id, flag, target, title_ru, f_min, f_max, f_step, f_def = by_xml_key[k]
                raw_min = elem.attrib.get(f"{ns_app}minValue")
                raw_max = elem.attrib.get(f"{ns_app}maxValue")
                raw_spu = elem.attrib.get(f"{ns_app}stepPerUnit")
                raw_def = elem.attrib.get(f"{ns_a}defaultValue") or elem.attrib.get(f"{ns_app}defaultValue")
                raw_title = elem.attrib.get(f"{ns_a}title") or ""

                low = float(raw_min) if raw_min is not None else f_min
                high = float(raw_max) if raw_max is not None else f_max
                step = round(1.0 / float(raw_spu), 6) if raw_spu and float(raw_spu) > 0 else f_step
                resolved_def = res_map.get(raw_def, raw_def) if raw_def else None
                try:
                    def_val = float(resolved_def) if resolved_def is not None else f_def
                except ValueError:
                    def_val = f_def
                title_en = res_map.get(raw_title, field_id)
                discovered[k] = {
                    "xml_key": xml_k, "id": field_id, "flag": flag, "target": target,
                    "title_ru": title_ru, "title_en": title_en,
                    "min": low, "max": high, "step": step, "default": def_val,
                }
        except Exception:
            pass

    result = []
    for spec in MAIN_SLIDER_SPECS:
        xml_k = spec[0]
        if xml_k in discovered:
            result.append(discovered[xml_k])
        else:
            _, field_id, flag, target, title_ru, low, high, step, def_val = spec
            result.append({
                "xml_key": xml_k, "id": field_id, "flag": flag, "target": target,
                "title_ru": title_ru, "title_en": field_id,
                "min": low, "max": high, "step": step, "default": def_val,
            })
    return result


def detect_photon_sha():
    build_yml = KIT / ".github" / "workflows" / "build.yml"
    if build_yml.is_file():
        m = re.search(r"PHOTON_SHA:\s*([0-9a-fA-F]{7,40})", build_yml.read_text(encoding="utf-8", errors="ignore"))
        if m:
            return m.group(1)
    install_sh = KIT / "install_wsl.sh"
    if install_sh.is_file():
        m = re.search(r'PHOTON_SHA:-([0-9a-fA-F]{7,40})', install_sh.read_text(encoding="utf-8", errors="ignore"))
        if m:
            return m.group(1)
    return "main"


def strip_cpp_comments(text):
    pattern = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*[\s\S]*?\*/')
    return pattern.sub(lambda m: m.group(0) if m.group(0).startswith('"') else " ", text)


def find_matching_paren(text, open_idx):
    depth, i, n = 0, open_idx, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                elif text[i] == '"':
                    break
                else:
                    i += 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def find_matching_brace(text, open_idx):
    depth, i, n = 0, open_idx, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                elif text[i] == '"':
                    break
                else:
                    i += 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def split_top_level(text, sep=","):
    parts, cur, depth, i, n = [], [], 0, 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            start = i
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                elif text[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
            cur.append(text[start:i])
            continue
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def parse_cpp_string_arg(arg_text):
    lits = re.findall(r'"((?:[^"\\]|\\.)*)"', arg_text)
    if not lits:
        return ""
    joined = []
    for lit in lits:
        try:
            joined.append(ast.literal_eval('"' + lit + '"'))
        except Exception:
            joined.append(lit)
    return "".join(joined)


def eval_cpp_num(expr):
    s = expr.strip()
    s = re.sub(r"(?<=\d)\.[fF]\b", ".0", s)
    s = re.sub(r"(?<=[\d.])[fF]\b", "", s)
    node = ast.parse(s, mode="eval").body

    def _eval(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.UnaryOp):
            v = _eval(n.operand)
            return -v if isinstance(n.op, ast.USub) else +v
        if isinstance(n, ast.BinOp):
            l, r = _eval(n.left), _eval(n.right)
            if isinstance(n.op, ast.Add): return l + r
            if isinstance(n.op, ast.Sub): return l - r
            if isinstance(n.op, ast.Mult): return l * r
            if isinstance(n.op, ast.Div): return l / r
        raise ValueError(f"Unsupported expr: {expr}")

    return _eval(node)


def parse_enums(text):
    enums = {}
    for m in re.finditer(r"\benum\s+class\s+(\w+)\s*\{", text):
        ename = m.group(1)
        end = find_matching_brace(text, m.end() - 1)
        if end == -1:
            continue
        body = text[m.end():end]
        entries = []
        for item in split_top_level(body, ","):
            item = item.strip()
            if not item:
                continue
            ident_m = re.match(r"^(\w+)", item)
            if not ident_m:
                continue
            ident = ident_m.group(1)
            val_m = re.search(r'TUNABLE_VALUE\s*\(\s*("(?:[^"\\]|\\.)*")\s*\)', item)
            lbl_m = re.search(r'TUNABLE_LABEL\s*\(\s*("(?:[^"\\]|\\.)*")\s*\)', item)
            val = parse_cpp_string_arg(val_m.group(1)) if val_m else ident
            lbl = parse_cpp_string_arg(lbl_m.group(1)) if lbl_m else ident
            entries.append({"value": val, "label": lbl, "ident": ident})
        if entries:
            enums[ename] = entries
    return enums


def parse_tunables_from_cpp(source_text, target):
    head = source_text.split("#ifndef PHOTON_DISCOVER_TUNABLES")[0]
    if "TUNABLE" not in head:
        return []
    clean = strip_cpp_comments(head)
    global_enums = parse_enums(clean)

    fields = []
    struct_re = re.compile(r"\bstruct\s+(?:TUNABLE_GROUP\s*\(\s*\"([^\"]*)\"\s*\)\s+)?(\w+)[^{;]*\{")
    pos = 0
    while True:
        sm = struct_re.search(clean, pos)
        if not sm:
            break
        group_attr, struct_name = sm.group(1), sm.group(2)
        java_name = group_attr or struct_name
        brace_open = sm.end() - 1
        brace_close = find_matching_brace(clean, brace_open)
        if brace_close == -1:
            break
        body = clean[brace_open + 1:brace_close]
        pos = brace_close + 1

        local_enums = {**global_enums, **parse_enums(body)}
        macro_re = re.compile(r"\b(TUNABLE_OPTION|TUNABLE_FILE|TUNABLE)\s*\(")
        mpos = 0
        while True:
            mm = macro_re.search(body, mpos)
            if not mm:
                break
            macro = mm.group(1)
            p_open = mm.end() - 1
            p_close = find_matching_paren(body, p_open)
            if p_close == -1:
                break
            args_raw = split_top_level(body[p_open + 1:p_close], ",")
            semi = body.find(";", p_close + 1)
            if semi == -1:
                break
            decl = body[p_close + 1:semi].strip()
            mpos = semi + 1

            if "{" in decl:
                continue

            if "=" in decl:
                lhs, rhs = decl.split("=", 1)
                default_raw = rhs.strip()
            else:
                lhs, default_raw = decl, ""
            lhs_tokens = lhs.strip().split()
            if len(lhs_tokens) < 2:
                continue
            field_name = lhs_tokens[-1]
            cpp_type = lhs_tokens[-2].split("::")[-1]

            category = parse_cpp_string_arg(args_raw[0]) if len(args_raw) > 0 else "General"
            title = parse_cpp_string_arg(args_raw[1]) if len(args_raw) > 1 else field_name
            desc = parse_cpp_string_arg(args_raw[2]) if len(args_raw) > 2 else ""

            key = field_name if target == "esd4d" else f"pref_tunable_{java_name}_{field_name}".lower()

            item = {
                "target": target,
                "group": java_name,
                "name": field_name,
                "key": key,
                "category": category,
                "title": title,
                "description": desc,
            }

            if macro == "TUNABLE_FILE" or cpp_type == "FilePath":
                item["type"] = "FILE"
                item["default"] = ""
            elif cpp_type == "bool":
                item["type"] = "BOOLEAN"
                item["default"] = (default_raw == "true")
            elif cpp_type in local_enums:
                entries = local_enums[cpp_type]
                ident_tail = default_raw.split("::")[-1]
                def_val = entries[0]["value"]
                for e in entries:
                    if e["ident"] == ident_tail:
                        def_val = e["value"]
                        break
                item["type"] = "CHOICE"
                item["choices"] = [{"value": e["value"], "label": e["label"]} for e in entries]
                item["default"] = def_val
            elif cpp_type in ("int", "float", "double"):
                low = eval_cpp_num(args_raw[3]) if len(args_raw) > 3 else 0.0
                high = eval_cpp_num(args_raw[4]) if len(args_raw) > 4 else 1.0
                step = eval_cpp_num(args_raw[5]) if len(args_raw) > 5 else 0.1
                def_val = eval_cpp_num(default_raw) if default_raw else low
                if cpp_type == "int":
                    item["type"] = "INTEGER"
                    item["min"] = int(round(low))
                    item["max"] = int(round(high))
                    item["step"] = int(round(step))
                    item["default"] = int(round(def_val))
                else:
                    item["type"] = "DECIMAL"
                    item["min"] = round(low, 6)
                    item["max"] = round(high, 6)
                    item["step"] = round(step, 6)
                    item["default"] = round(def_val, 6)
            else:
                continue

            fields.append(item)
    return fields


def discover_from_local(sha):
    photon_root = KIT / "PhotonCamera" / "app" / "src" / "main"
    cpp_root = photon_root / "cpp"
    if not cpp_root.is_dir():
        return None
    fields = []
    for sub, target in (("esd4d", "esd4d"), ("postpipeline", "post")):
        sub_dir = cpp_root / sub
        if not sub_dir.is_dir():
            continue
        for p in sorted(sub_dir.rglob("*")):
            if p.suffix in (".cpp", ".hpp") and not any(x in p.parts for x in ("tools", "tests", "cmake")):
                txt = p.read_text(encoding="utf-8", errors="ignore")
                if "TUNABLE" in txt:
                    fields.extend(parse_tunables_from_cpp(txt, target))

    res_root = photon_root / "res"
    prefs_xml = (res_root / "xml" / "preferences.xml").read_text(encoding="utf-8", errors="ignore") if (res_root / "xml" / "preferences.xml").is_file() else ""
    defs_xml = (res_root / "values" / "default_prefs.xml").read_text(encoding="utf-8", errors="ignore") if (res_root / "values" / "default_prefs.xml").is_file() else ""
    strs_xml = (res_root / "values" / "strings.xml").read_text(encoding="utf-8", errors="ignore") if (res_root / "values" / "strings.xml").is_file() else ""
    main_sliders = parse_main_sliders_from_xml(prefs_xml, defs_xml, strs_xml)

    return {"sha": sha, "source": "local:PhotonCamera", "fields": fields, "main_sliders": main_sliders} if fields else None


def discover_from_github(sha):
    tree_url = f"https://api.github.com/repos/eszdman/PhotonCamera/git/trees/{sha}?recursive=1"
    req = urllib.request.Request(tree_url, headers={"User-Agent": "photon-replay-kit"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        tree = json.loads(resp.read().decode("utf-8"))["tree"]

    def fetch_raw(rel_path):
        url = f"https://raw.githubusercontent.com/eszdman/PhotonCamera/{sha}/{rel_path}"
        r_req = urllib.request.Request(url, headers={"User-Agent": "photon-replay-kit"})
        with urllib.request.urlopen(r_req, timeout=15) as r:
            return r.read().decode("utf-8", "ignore")

    fields = []
    xml_paths = set()
    for entry in tree:
        p = entry["path"]
        if p in ("app/src/main/res/xml/preferences.xml",
                 "app/src/main/res/values/default_prefs.xml",
                 "app/src/main/res/values/strings.xml"):
            xml_paths.add(p)
            continue
        if not p.endswith((".cpp", ".hpp")):
            continue
        if any(x in p for x in ("/tools/", "/tests/", "/cmake/")):
            continue
        if p.startswith("app/src/main/cpp/esd4d/"):
            target = "esd4d"
        elif p.startswith("app/src/main/cpp/postpipeline/"):
            target = "post"
        else:
            continue

        txt = fetch_raw(p)
        if "TUNABLE" in txt:
            fields.extend(parse_tunables_from_cpp(txt, target))

    prefs_xml = fetch_raw("app/src/main/res/xml/preferences.xml") if "app/src/main/res/xml/preferences.xml" in xml_paths else ""
    defs_xml = fetch_raw("app/src/main/res/values/default_prefs.xml") if "app/src/main/res/values/default_prefs.xml" in xml_paths else ""
    strs_xml = fetch_raw("app/src/main/res/values/strings.xml") if "app/src/main/res/values/strings.xml" in xml_paths else ""
    main_sliders = parse_main_sliders_from_xml(prefs_xml, defs_xml, strs_xml)

    return {"sha": sha, "source": f"github:{sha[:8]}", "fields": fields, "main_sliders": main_sliders}


def get_schema(force_refresh=False):
    sha = detect_photon_sha()
    if not force_refresh and SCHEMA_CACHE.is_file():
        try:
            cached = json.loads(SCHEMA_CACHE.read_text(encoding="utf-8"))
            if cached.get("sha") == sha and cached.get("fields") and cached.get("main_sliders"):
                return cached
        except Exception:
            pass

    schema = discover_from_local(sha)
    if not schema:
        try:
            schema = discover_from_github(sha)
        except Exception as exc:
            if SCHEMA_CACHE.is_file():
                cached = json.loads(SCHEMA_CACHE.read_text(encoding="utf-8"))
                cached.setdefault("main_sliders", default_main_sliders())
                cached["warning"] = f"Используется оффлайн-кэш ({exc})"
                return cached
            return {"sha": sha, "source": "unavailable", "fields": [], "main_sliders": default_main_sliders(), "error": str(exc)}

    SCHEMA_CACHE.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA_CACHE.write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    return schema


# ---------------------------------------------------------------- options --

def build_argv(form):
    """Mirror replay_burst.py's argparse; returns (argv, out_dir, stem)."""
    burst = (form.get("burst") or "").strip()
    if not burst:
        default_dir = KIT / "burst"
        if default_dir.exists():
            burst = str(default_dir)
        else:
            raise UserError("burst не выбран: укажите путь или положите кадры в папку burst/")
    burst = os.path.expanduser(burst)
    burst_p = Path(burst)
    if not burst_p.exists():
        raise UserError(f"не найден файл или папка: {burst}")

    out = (form.get("out") or "").strip() or "out"
    out_dir = Path(out) if Path(out).is_absolute() else KIT / out

    argv = [sys.executable, "-u", str(KIT / "replay_burst.py"), str(burst_p), "-o", str(out_dir)]
    for flag, val in (("--motion", form.get("motion")), ("--tone", form.get("tone")),
                      ("--rotation", form.get("rotation")), ("--cfa", form.get("cfa"))):
        val = (val or "").strip()
        if val:
            argv += [flag, val]

    schema = get_schema(force_refresh=False)
    slider_defs = {s["id"]: s for s in (schema.get("main_sliders") or default_main_sliders())}
    for field_id, spec in slider_defs.items():
        raw_val = form.get(field_id)
        if raw_val is None or str(raw_val).strip() == "":
            continue
        try:
            f_val = float(raw_val)
        except ValueError:
            raise UserError(f"{spec['flag']}: ожидалось число, получено {raw_val!r}")
        if abs(f_val - float(spec["default"])) > 1e-6:
            argv += [spec["flag"], f"{f_val:.6g}"]

    ns = (form.get("noise_s") or "").strip()
    no = (form.get("noise_o") or "").strip()
    if ns or no:
        if not (ns and no):
            raise UserError("--noise: укажите оба значения S и O (или оба пустыми)")
        try:
            float(ns), float(no)
        except ValueError:
            raise UserError("--noise: S и O должны быть числами")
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

    esd_lines = []
    esd_dict = form.get("esd4d_tunables") or {}
    for k, v in esd_dict.items():
        esd_lines.append(f"{k}={v}")
    raw_tun = (form.get("tunables") or "").strip()
    if raw_tun:
        esd_lines.append(raw_tun)

    if esd_lines:
        out_dir.mkdir(parents=True, exist_ok=True)
        tun_file = out_dir / "tunables_last.txt"
        tun_file.write_text("\n".join(esd_lines) + "\n", encoding="utf-8", newline="\n")
        argv += ["--tunables", str(tun_file)]

    prefs_dict = form.get("post_prefs") or {}
    for k, v in prefs_dict.items():
        argv += ["--pref", f"{k}={v}"]

    build = (form.get("build") or "").strip()
    if build:
        argv += ["--build", build]

    stem = burst_p.name.rsplit(".zip", 1)[0] if burst_p.is_file() else burst_p.name
    return argv, out_dir, stem


def result_files(out_dir, stem):
    names = []
    for suffix in ("_replay.jpg", "_gain.png", "_replay.dng", "_report.json"):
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

        candidates = [root] + [d for d in root.iterdir() if d.is_dir() and not d.name.endswith("_work")]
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
        except Exception as exc:
            state["log"].append(f"\n[gui] {exc}\n")
            state["code"] = 1
        finally:
            state["running"] = False
            state["finished"] = time.time()

    threading.Thread(target=worker, daemon=True).start()
    return shlex.join(argv)


def read_jpg_exif(out_dir, stem):
    jpg_path = Path(out_dir) / f"{stem}_replay.jpg"
    if jpg_path.is_file():
        try:
            from PIL import Image
            with Image.open(jpg_path) as im:
                desc = im.getexif().get(270)
                if desc:
                    return str(desc)
        except Exception:
            pass
    report_path = Path(out_dir) / f"{stem}_report.json"
    if report_path.is_file():
        try:
            data = json.loads(report_path.read_text(encoding="utf-8"))
            return data.get("exif_description") or ""
        except Exception:
            pass
    return ""


def status_payload():
    started, finished = state.get("started"), state.get("finished")
    elapsed = int((finished or time.time()) - started) if started else 0
    files, exif_text = [], ""
    if state.get("code") == 0 and state.get("out"):
        files = result_files(state["out"], state["stem"])
        exif_text = read_jpg_exif(state["out"], state["stem"])
    return {"running": state["running"], "code": state["code"],
            "elapsed_s": elapsed, "log": "".join(state["log"]),
            "files": files, "exif": exif_text, "cmd": state["cmd"]}


# ------------------------------------------------------------------ pages --

PAGE = r"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<title>PhotonCamera Studio · Replay</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root {
  color-scheme: dark;
  --bg: #0b0d12;
  --surface: #131720;
  --card: #181e2a;
  --border: #262f42;
  --accent: #3b82f6;
  --accent-soft: rgba(59,130,246,0.14);
  --text: #eef1f7;
  --muted: #8c96ab;
  --dim: #5d677d;
  --ok: #34d399;
  --err: #f87171;
  --mono: ui-monospace, SFMono-Regular, Consolas, monospace;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font: 14px/1.45 "Inter", system-ui, -apple-system, sans-serif;
  background: var(--bg);
  color: var(--text);
}

/* Header */
.topbar {
  position: sticky; top: 0; z-index: 30;
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
  padding: 10px 22px;
  background: rgba(11,13,18,0.9);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border);
}
.brand { display: flex; align-items: center; gap: 10px; }
.brand-dot {
  width: 11px; height: 11px; border-radius: 50%;
  background: linear-gradient(135deg, #60a5fa, #3b82f6);
  box-shadow: 0 0 12px rgba(59,130,246,0.7);
}
.brand h1 { font-size: 16.5px; margin: 0; font-weight: 650; letter-spacing: -0.01em; }
.badge {
  font-size: 11.5px; padding: 3px 9px; border-radius: 99px;
  background: var(--card); border: 1px solid var(--border); color: var(--muted);
}
.badge.accent { background: var(--accent-soft); border-color: rgba(59,130,246,0.4); color: #93c5fd; }
.save-ind { font-size: 11.5px; color: var(--ok); opacity: 0; transition: opacity .3s; }
.save-ind.show { opacity: 1; }

.top-actions { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.btn-ghost {
  background: var(--card); color: var(--text); border: 1px solid var(--border);
  border-radius: 8px; padding: 6px 11px; font-size: 12.5px; cursor: pointer;
  transition: .15s; white-space: nowrap;
}
.btn-ghost:hover { border-color: #465575; background: #1e2534; }
.btn-ghost.active { border-color: var(--accent); background: var(--accent-soft); color: #93c5fd; }
.btn-ghost.danger:hover { border-color: rgba(248,113,113,0.6); color: var(--err); }

/* Preset bar */
.preset-bar {
  display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
  padding: 10px 14px; background: #10141c; border-bottom: 1px solid var(--border);
}
.preset-bar label { font-size: 12px; color: var(--muted); font-weight: 600; white-space: nowrap; }
.preset-select { width: auto !important; min-width: 170px; max-width: 240px; padding: 5px 8px !important; font-size: 13px !important; }
.preset-input { width: auto !important; min-width: 150px; flex: 1; max-width: 220px; padding: 5px 9px !important; font-size: 13px !important; }

/* Main layout */
.workspace {
  display: grid;
  grid-template-columns: minmax(480px, 1.15fr) minmax(380px, 0.85fr);
  gap: 18px;
  max-width: 1640px;
  margin: 0 auto;
  padding: 16px 22px;
  align-items: start;
}
@media (max-width: 1080px) {
  .workspace { grid-template-columns: 1fr; }
}

.panel {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  overflow: hidden;
}

/* Search & Tabs */
.settings-toolbar {
  display: flex; gap: 10px; align-items: center; padding: 10px 14px;
  border-bottom: 1px solid var(--border); background: var(--card);
}
.search-box {
  flex: 1; background: var(--bg); color: var(--text);
  border: 1px solid var(--border); border-radius: 8px; padding: 6px 11px; font: inherit;
}
.search-box:focus { outline: none; border-color: var(--accent); }

.tabs {
  display: flex; gap: 4px; overflow-x: auto; padding: 9px 12px;
  border-bottom: 1px solid var(--border); background: #10141c;
  scrollbar-width: thin;
}
.tab {
  white-space: nowrap; border: 1px solid transparent; background: transparent;
  color: var(--muted); padding: 6px 11px; border-radius: 8px; cursor: pointer;
  font-size: 12.8px; font-weight: 500; transition: .15s;
  display: flex; align-items: center; gap: 6px;
}
.tab:hover { color: var(--text); background: rgba(255,255,255,0.04); }
.tab.active {
  background: var(--accent-soft); color: #93c5fd;
  border-color: rgba(59,130,246,0.35);
}
.tab .cnt {
  font-size: 10.5px; background: var(--accent); color: #fff;
  padding: 0 5px; border-radius: 99px; font-weight: 600;
}

.tab-content { padding: 14px; max-height: calc(100vh - 255px); overflow-y: auto; }
@media (max-width: 1080px) { .tab-content { max-height: none; } }

/* Control Cards */
.group-title {
  font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em;
  color: var(--muted); margin: 14px 0 8px; font-weight: 650;
}
.group-title:first-child { margin-top: 0; }

.grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; }

.ctrl {
  background: var(--card); border: 1px solid var(--border); border-radius: 10px;
  padding: 10px 12px; margin-bottom: 8px; transition: border-color .15s;
}
.ctrl.modified { border-left: 3px solid var(--accent); }
.ctrl-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
.ctrl-label { font-weight: 550; font-size: 13.5px; color: var(--text); }
.ctrl-meta { display: flex; align-items: center; gap: 6px; margin-top: 2px; }
.ctrl-key { font-family: var(--mono); font-size: 11px; color: var(--dim); }
.tag-pill {
  font-size: 10px; font-family: var(--mono); padding: 1px 5px; border-radius: 4px;
  background: rgba(255,255,255,0.05); color: var(--muted);
}
.ctrl-desc { font-size: 12px; color: var(--muted); margin: 5px 0 0; line-height: 1.38; }

.reset-btn {
  background: transparent; border: 0; color: var(--muted); cursor: pointer;
  font-size: 14px; padding: 0 4px; line-height: 1; visibility: hidden;
}
.ctrl.modified .reset-btn { visibility: visible; color: #93c5fd; }
.reset-btn:hover { color: #fff; }

/* Inputs */
input[type=text], input[type=number], select, textarea {
  width: 100%; background: var(--bg); color: var(--text);
  border: 1px solid var(--border); border-radius: 7px; padding: 6px 9px; font: inherit;
}
input:focus, select:focus, textarea:focus { outline: none; border-color: var(--accent); }

.slider-row { display: flex; align-items: center; gap: 10px; margin-top: 8px; }
input[type=range] {
  flex: 1; accent-color: var(--accent); cursor: pointer; height: 5px;
}
.num-box { width: 88px !important; text-align: right; font-family: var(--mono); font-size: 12.5px; padding: 4px 7px !important; }

/* Toggle Switch */
.switch { position: relative; display: inline-block; width: 40px; height: 22px; flex-shrink: 0; }
.switch input { opacity: 0; width: 0; height: 0; }
.slider-sw {
  position: absolute; cursor: pointer; inset: 0;
  background: #2b3448; border-radius: 99px; transition: .2s;
}
.slider-sw:before {
  content: ""; position: absolute; height: 16px; width: 16px; left: 3px; bottom: 3px;
  background: #cbd5e1; border-radius: 50%; transition: .2s;
}
.switch input:checked + .slider-sw { background: var(--accent); }
.switch input:checked + .slider-sw:before { transform: translateX(18px); background: #fff; }

/* Right Column */
.right-col { position: sticky; top: 64px; display: flex; flex-direction: column; gap: 14px; }
@media (max-width: 1080px) { .right-col { position: static; } }

.run-bar {
  padding: 13px 16px; display: flex; align-items: center; justify-content: space-between; gap: 12px;
  background: var(--card); border-bottom: 1px solid var(--border);
}
#run {
  background: linear-gradient(135deg, #3b82f6, #2563eb);
  color: #fff; border: 0; border-radius: 10px; padding: 9px 22px;
  font-size: 14.5px; font-weight: 600; cursor: pointer;
  box-shadow: 0 4px 14px rgba(37,99,235,0.35); transition: .15s;
}
#run:hover:not(:disabled) { filter: brightness(1.08); transform: translateY(-1px); }
#run:disabled { opacity: .5; cursor: default; }
#status { font-size: 13.5px; font-weight: 500; color: var(--muted); }
#status.ok { color: var(--ok); }
#status.err { color: var(--err); }

.box-pad { padding: 12px 14px; }
pre {
  background: #080a0e; border: 1px solid var(--border); border-radius: 8px;
  padding: 10px 12px; font: 12px/1.48 var(--mono); white-space: pre-wrap;
  word-break: break-all; margin: 0;
}
#cmd { color: #86efac; max-height: 92px; overflow: auto; }
#log { max-height: 220px; overflow: auto; color: #cbd5e1; }

.preview-box { padding: 14px; }
.preview-img {
  width: 100%; max-height: 520px; object-fit: contain; border-radius: 10px;
  border: 1px solid var(--border); background: #07090c; display: block; margin-bottom: 10px;
  cursor: zoom-in;
}
.file-links { display: flex; flex-wrap: wrap; gap: 8px; }
.file-chip {
  display: inline-flex; align-items: center; gap: 6px;
  padding: 5px 11px; border-radius: 7px; font-size: 12.5px;
  background: var(--card); border: 1px solid var(--border); color: #93c5fd;
  text-decoration: none;
}
.file-chip:hover { border-color: var(--accent); background: var(--accent-soft); }
.empty-preview {
  padding: 36px 16px; text-align: center; color: var(--dim);
  border: 1px dashed var(--border); border-radius: 10px; font-size: 13px;
}
</style></head>
<body>

<div class="topbar">
  <div class="brand">
    <div class="brand-dot"></div>
    <h1>PhotonCamera Replay Studio</h1>
    <span id="schema_badge" class="badge accent">Загрузка схемы…</span>
    <span id="save_ind" class="save-ind">✓ Сохранено на диск</span>
  </div>
  <div class="top-actions">
    <button class="btn-ghost" id="btn_only_mod" onclick="toggleOnlyModified()">Изменённые: <span id="mod_count">0</span></button>
    <button class="btn-ghost" onclick="resetAllTunables()">Сбросить все</button>
    <button class="btn-ghost" onclick="refreshSchema()">🔄 Обновить схему</button>
  </div>
</div>

<div class="workspace">
  <!-- LEFT: Presets & Settings -->
  <div class="panel">
    <div class="preset-bar">
      <label>Пресеты (presets/):</label>
      <select id="preset_select" class="preset-select" onchange="onPresetSelected()"></select>
      <button class="btn-ghost" onclick="applySelectedPreset()" title="Загрузить выбранный пресет">Загрузить</button>
      <input type="text" id="preset_name" class="preset-input" placeholder="Имя нового пресета…">
      <button class="btn-ghost" onclick="saveCurrentAsPreset()" title="Сохранить текущие настройки в presets/">💾 Сохранить</button>
      <button class="btn-ghost danger" onclick="deleteSelectedPreset()" title="Удалить выбранный пресет">🗑</button>
    </div>

    <div class="settings-toolbar">
      <input type="text" id="search" class="search-box" placeholder="🔍 Поиск настройки по названию или ключу (например: noise, contrast, sharp)…" oninput="renderActiveTab()">
    </div>
    <div class="tabs" id="tabs"></div>
    <div class="tab-content" id="tab_body"></div>
  </div>

  <!-- RIGHT: Runner, Preview, EXIF & Console -->
  <div class="right-col">
    <div class="panel">
      <div class="run-bar">
        <button id="run" onclick="runPipeline()">▶ Прогнать пайплайн</button>
        <span id="status">Готов к запуску</span>
      </div>
      <div class="preview-box" id="results">
        <div class="empty-preview">Здесь появится готовое изображение и файлы результата (.jpg / .dng)</div>
      </div>
    </div>

    <div class="panel" id="exif_panel" style="display:none">
      <div class="box-pad">
        <div class="group-title">EXIF параметры снимка (ImageDescription из JPG)</div>
        <pre id="exif_box" style="color:#93c5fd;max-height:240px;overflow:auto">—</pre>
      </div>
    </div>

    <div class="panel">
      <div class="box-pad">
        <div class="group-title">CLI команда (только изменённые параметры)</div>
        <pre id="cmd">—</pre>
        <div class="group-title" style="margin-top:12px">Журнал Vulkan / ESD4D / Post</div>
        <pre id="log">Ожидание запуска…</pre>
      </div>
    </div>
  </div>
</div>

<script>
const STORAGE_KEY = 'photon_replay_studio_v3';
const BASE_PRESET_KEYS = [
  'motion', 'merge_strength', 'denoise_strength',
  'sharpness', 'saturation', 'contrast', 'shadows',
  'cfa', 'rotation', 'noise_s', 'noise_o', 'noise_profile_occurrence',
  'fixed_noise', 'gainmap', 'keep_intermediate', 'tunables'
];

let SCHEMA = { sha: '', source: '', fields: [], main_sliders: [] };
let BURSTS = [];
let PRESETS = [];
let VALUES = {};
let BASE = {
  burst_pick: '', burst: '', out: 'out', motion: 'halide',
  merge_strength: 0, denoise_strength: 0,
  sharpness: 0.20, saturation: 1.0, contrast: 0.0, shadows: 0.0,
  cfa: '', rotation: '', noise_s: '', noise_o: '',
  noise_profile_occurrence: '', fixed_noise: false, gainmap: false,
  keep_intermediate: false, tunables: '', build: ''
};
let activeTab = '__io__';
let onlyModified = false;
let busy = false;
let saveTimer = null;

const TAB_GROUPS = [
  { id: '__io__',       label: '📁 Бёрст и I/O',     cats: [] },
  { id: 'align_merge',  label: '⚡ Слияние (ESD4D)', cats: ['Alignment', 'Merge'] },
  { id: 'color_tone',   label: '🎨 Цвет и Тон',      cats: ['Color & Tone', 'Auto Exposure', 'LLF'] },
  { id: 'denoise',      label: '✨ Шумодав',         cats: ['Denoise', 'Demosaic', 'Bayer2Float', 'ABLC'] },
  { id: 'detail',       label: '🔍 Детали и Кроп',   cats: ['Capture Deconvolution', 'Unsharp mask', 'Sharpening', 'Upscale'] },
];

function flashSaved() {
  const el = document.getElementById('save_ind');
  el.classList.add('show');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove('show'), 1400);
}

function saveState() {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify({ VALUES, BASE, activeTab })); } catch(e) {}
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    try {
      await fetch('/api/state', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ VALUES, BASE, activeTab })
      });
      flashSaved();
    } catch(e) {}
  }, 250);
}

async function loadState() {
  let loaded = false;
  try {
    const r = await fetch('/api/state');
    const disk = await r.json();
    if (disk && (disk.VALUES || disk.BASE)) {
      if (disk.VALUES) VALUES = disk.VALUES;
      if (disk.BASE) BASE = { ...BASE, ...disk.BASE };
      if (disk.activeTab) activeTab = disk.activeTab;
      loaded = true;
    }
  } catch(e) {}
  if (!loaded) {
    try {
      const s = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}');
      if (s.VALUES) VALUES = s.VALUES;
      if (s.BASE) BASE = { ...BASE, ...s.BASE };
      if (s.activeTab) activeTab = s.activeTab;
    } catch(e) {}
  }
}

/* --- Presets API --- */
async function refreshPresetsList(selectName = '') {
  try {
    PRESETS = await (await fetch('/api/presets')).json();
  } catch(e) { PRESETS = []; }
  const sel = document.getElementById('preset_select');
  sel.innerHTML = '';
  const def = document.createElement('option');
  def.value = '';
  def.textContent = PRESETS.length ? '— выбрать пресет —' : '— нет пресетов —';
  sel.appendChild(def);
  for (const p of PRESETS) {
    const o = document.createElement('option');
    o.value = p.name;
    o.textContent = `${p.name} (${p.changes} изм.)`;
    if (selectName && p.name === selectName) o.selected = true;
    sel.appendChild(o);
  }
}

function onPresetSelected() {
  const val = document.getElementById('preset_select').value;
  if (val) document.getElementById('preset_name').value = val;
}

async function saveCurrentAsPreset() {
  const name = document.getElementById('preset_name').value.trim();
  if (!name) { alert('Введите имя пресета в поле рядом'); return; }
  const presetBase = {};
  for (const k of BASE_PRESET_KEYS) presetBase[k] = BASE[k];
  try {
    const r = await fetch('/api/presets/save', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, sha: SCHEMA.sha, VALUES, BASE: presetBase })
    });
    const j = await r.json();
    if (!j.ok) { alert('Ошибка: ' + j.error); return; }
    await refreshPresetsList(j.name);
    flashSaved();
  } catch(e) { alert('Ошибка сохранения: ' + e); }
}

async function applySelectedPreset() {
  const name = document.getElementById('preset_select').value;
  if (!name) { alert('Выберите пресет из списка'); return; }
  try {
    const r = await fetch('/api/presets/load', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name })
    });
    const j = await r.json();
    if (!j.ok) { alert('Ошибка: ' + j.error); return; }
    const p = j.preset;
    VALUES = p.VALUES ? { ...p.VALUES } : {};
    if (p.BASE) {
      for (const k of BASE_PRESET_KEYS) {
        if (k in p.BASE) BASE[k] = p.BASE[k];
      }
    }
    saveState();
    updateModCount();
    renderActiveTab();
  } catch(e) { alert('Ошибка загрузки: ' + e); }
}

async function deleteSelectedPreset() {
  const name = document.getElementById('preset_select').value;
  if (!name) return;
  if (!confirm(`Удалить пресет «${name}» с диска?`)) return;
  try {
    await fetch('/api/presets/delete', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name })
    });
    document.getElementById('preset_name').value = '';
    await refreshPresetsList();
  } catch(e) { alert('Ошибка удаления: ' + e); }
}

/* --- Tabs & Tunables --- */
function getMainSliders() {
  return (SCHEMA.main_sliders && SCHEMA.main_sliders.length) ? SCHEMA.main_sliders : [
    { id: 'denoise_strength', flag: '--denoise-strength', target: 'POST',  title_ru: 'Сила шумоподавления', title_en: 'Noise Reduction Strength', min: -6, max: 4, step: 0.1, default: 0 },
    { id: 'merge_strength',   flag: '--merge-strength',   target: 'ESD4D', title_ru: 'Сила слияния шума',   title_en: 'Noise Merge Strength',     min: -4, max: 8, step: 0.1, default: 0 },
    { id: 'sharpness',        flag: '--sharpness',        target: 'POST',  title_ru: 'Резкость',            title_en: 'Sharpness',                min: -0.2, max: 1.0, step: 0.05, default: 0.20 },
    { id: 'saturation',       flag: '--saturation',       target: 'POST',  title_ru: 'Насыщенность',        title_en: 'Saturation',               min: 0, max: 3, step: 0.1, default: 1.0 },
    { id: 'contrast',         flag: '--contrast',         target: 'POST',  title_ru: 'Контраст',            title_en: 'Contrast',                 min: 0, max: 3, step: 0.1, default: 0.0 },
    { id: 'shadows',          flag: '--shadows',          target: 'POST',  title_ru: 'Тени',                title_en: 'Shadows',                  min: -1, max: 2, step: 0.1, default: 0.0 },
  ];
}

function isMainSliderModified(s) {
  const raw = BASE[s.id];
  const val = (raw === '' || raw === null || raw === undefined || !Number.isFinite(Number(raw))) ? s.default : Number(raw);
  return Math.abs(val - s.default) > 1e-6;
}

function fieldTabId(cat) {
  for (const g of TAB_GROUPS) {
    if (g.cats.includes(cat)) return g.id;
  }
  return 'other';
}

function modifiedInTab(tabId) {
  if (tabId === '__io__') {
    return getMainSliders().filter(isMainSliderModified).length;
  }
  return SCHEMA.fields.filter(f => f.key in VALUES && fieldTabId(f.category) === tabId).length;
}

function updateModCount() {
  const n = Object.keys(VALUES).length + getMainSliders().filter(isMainSliderModified).length;
  document.getElementById('mod_count').textContent = n;
  renderTabs();
}

function setFieldVal(key, rawVal, field) {
  let val = rawVal;
  if (field.type === 'INTEGER' || field.type === 'DECIMAL') {
    let num = Number(val);
    if (!Number.isFinite(num)) num = field.default;
    if (field.min !== undefined) num = Math.max(field.min, num);
    if (field.max !== undefined) num = Math.min(field.max, num);
    val = field.type === 'INTEGER' ? Math.round(num) : Number(num.toFixed(6));
  } else if (field.type === 'BOOLEAN') {
    val = Boolean(val);
  }

  const isDef = (val === field.default) || (field.type === 'DECIMAL' && Math.abs(val - field.default) < 1e-7);
  if (isDef) delete VALUES[key];
  else VALUES[key] = val;

  saveState();
  updateModCount();

  const card = document.querySelector(`.ctrl[data-key="${key}"]`);
  if (card) {
    card.classList.toggle('modified', key in VALUES);
    const rng = card.querySelector('input[type=range]');
    const num = card.querySelector('input[type=number]');
    if (rng && document.activeElement !== rng) rng.value = val;
    if (num && document.activeElement !== num) num.value = val;
  }
}

function setMainSliderVal(id, rawVal, commitRender = false) {
  const s = getMainSliders().find(x => x.id === id);
  if (!s) return;
  let num = Number(rawVal);
  if (!Number.isFinite(num)) num = s.default;
  num = Math.max(s.min, Math.min(s.max, num));
  num = Number(num.toFixed(6));
  BASE[id] = num;
  saveState();
  updateModCount();
  const card = document.getElementById('ctrl_main_' + id);
  if (card) {
    card.classList.toggle('modified', isMainSliderModified(s));
    const rng = card.querySelector('input[type=range]');
    const box = card.querySelector('input[type=number]');
    if (rng && document.activeElement !== rng) rng.value = num;
    if (box && document.activeElement !== box) box.value = num;
  }
  if (commitRender) renderActiveTab();
}

function resetField(key) {
  delete VALUES[key];
  saveState();
  updateModCount();
  renderActiveTab();
}

function resetAllTunables() {
  VALUES = {};
  for (const s of getMainSliders()) {
    BASE[s.id] = s.default;
  }
  BASE.motion = 'halide';
  BASE.fixed_noise = false;
  BASE.noise_s = '';
  BASE.noise_o = '';
  saveState();
  updateModCount();
  renderActiveTab();
}

function toggleOnlyModified() {
  onlyModified = !onlyModified;
  document.getElementById('btn_only_mod').classList.toggle('active', onlyModified);
  renderActiveTab();
}

function renderTabs() {
  const hasOther = SCHEMA.fields.some(f => fieldTabId(f.category) === 'other');
  const tabs = [...TAB_GROUPS];
  if (hasOther) tabs.push({ id: 'other', label: '⚙ Прочее', cats: [] });

  const container = document.getElementById('tabs');
  container.innerHTML = '';
  for (const t of tabs) {
    const btn = document.createElement('button');
    btn.className = 'tab' + (activeTab === t.id ? ' active' : '');
    const cnt = modifiedInTab(t.id);
    btn.innerHTML = t.label + (cnt ? ` <span class="cnt">${cnt}</span>` : '');
    btn.onclick = () => { activeTab = t.id; saveState(); renderTabs(); renderActiveTab(); };
    container.appendChild(btn);
  }
}

function plural(n, one, few, many) {
  const m10 = n % 10, m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
  return many;
}

function renderIOTab(box) {
  const burstOptions = BURSTS.length
    ? BURSTS.map(b => `<option value="${esc(b.path)}" ${BASE.burst_pick === b.path ? 'selected' : ''}>${esc(b.name)} — ${b.frames} ${plural(b.frames,'кадр','кадра','кадров')}, ${b.mb} МБ (${esc(b.where)})</option>`).join('')
    : '<option value="">— архивы не найдены, укажите путь вручную ниже —</option>';

  const slidersHtml = getMainSliders().map(s => {
    const raw = BASE[s.id];
    const val = (raw === '' || raw === null || raw === undefined || !Number.isFinite(Number(raw))) ? s.default : Number(raw);
    const mod = Math.abs(val - s.default) > 1e-6;
    return `
      <div class="ctrl ${mod ? 'modified' : ''}" id="ctrl_main_${s.id}">
        <div class="ctrl-head">
          <div>
            <div class="ctrl-label">${esc(s.title_ru)} (${esc(s.flag)})</div>
            <div class="ctrl-meta"><span class="tag-pill">${esc(s.target)}</span><span class="ctrl-key">${esc(s.title_en)} (${s.min}..${s.max}, дефолт ${s.default})</span></div>
          </div>
          <button class="reset-btn" title="Сбросить к ${s.default}" onclick="setMainSliderVal('${s.id}', ${s.default}, true)">↺</button>
        </div>
        <div class="slider-row">
          <input type="range" min="${s.min}" max="${s.max}" step="${s.step}" value="${val}"
            oninput="setMainSliderVal('${s.id}', this.value, false)">
          <input type="number" class="num-box" min="${s.min}" max="${s.max}" step="${s.step}" value="${val}"
            onchange="setMainSliderVal('${s.id}', this.value, true)">
        </div>
      </div>`;
  }).join('');

  box.innerHTML = `
    <div class="group-title">Источник бёрста</div>
    <div class="ctrl">
      <label class="ctrl-label">Найденные бёрсты</label>
      <div style="margin-top:6px"><select id="base_burst_pick" onchange="BASE.burst_pick=this.value;saveState()">${burstOptions}</select></div>
      <label class="ctrl-label" style="display:block;margin-top:10px">…или путь вручную (пусто = папка burst/)</label>
      <div style="margin-top:5px"><input type="text" id="base_burst" value="${esc(BASE.burst)}" placeholder="burst/ или путь к .zip" oninput="BASE.burst=this.value;saveState()"></div>
      <label class="ctrl-label" style="display:block;margin-top:10px">Папка результатов (-o)</label>
      <div style="margin-top:5px"><input type="text" id="base_out" value="${esc(BASE.out)}" oninput="BASE.out=this.value;saveState()"></div>
    </div>

    <div class="group-title">Основные ползунки камеры (автоматически из preferences.xml)</div>
    <div class="grid-2">${slidersHtml}</div>

    <div class="group-title">Базовые параметры запуска</div>
    <div class="grid-2">
      <div class="ctrl">
        <div class="ctrl-label">Выравнивание (--motion)</div>
        <div style="margin-top:6px"><select onchange="BASE.motion=this.value;saveState()">
          ${['halide','flownet','off'].map(m => `<option value="${m}" ${BASE.motion===m?'selected':''}>${m}</option>`).join('')}
        </select></div>
      </div>
      <div class="ctrl">
        <div class="ctrl-label">CFA-паттерн (--cfa)</div>
        <div style="margin-top:6px"><select onchange="BASE.cfa=this.value;saveState()">
          <option value="" ${BASE.cfa===''?'selected':''}>Авто из EXIF</option>
          <option value="0" ${BASE.cfa==='0'?'selected':''}>0 — RGGB</option>
          <option value="1" ${BASE.cfa==='1'?'selected':''}>1 — GRBG</option>
          <option value="2" ${BASE.cfa==='2'?'selected':''}>2 — GBRG</option>
          <option value="3" ${BASE.cfa==='3'?'selected':''}>3 — BGGR</option>
        </select></div>
      </div>
      <div class="ctrl">
        <div class="ctrl-label">Поворот (--rotation)</div>
        <div style="margin-top:6px"><select onchange="BASE.rotation=this.value;saveState()">
          <option value="" ${BASE.rotation===''?'selected':''}>Без поворота</option>
          ${['0','90','180','270'].map(r => `<option value="${r}" ${BASE.rotation===r?'selected':''}>${r}°</option>`).join('')}
        </select></div>
      </div>
    </div>

    <div class="group-title">Модель шума и опции</div>
    <div class="grid-2">
      <div class="ctrl">
        <div class="ctrl-label">Шум S / O (--noise)</div>
        <div style="display:flex;gap:6px;margin-top:6px">
          <input type="text" value="${esc(BASE.noise_s)}" placeholder="S (из EXIF)" oninput="BASE.noise_s=this.value;saveState()">
          <input type="text" value="${esc(BASE.noise_o)}" placeholder="O (из EXIF)" oninput="BASE.noise_o=this.value;saveState()">
        </div>
      </div>
      <div class="ctrl">
        <div class="ctrl-label">Индекс NoiseProfile</div>
        <div style="margin-top:6px"><input type="text" value="${esc(BASE.noise_profile_occurrence)}" placeholder="авто (или 0 / 1)" oninput="BASE.noise_profile_occurrence=this.value;saveState()"></div>
      </div>
    </div>

    <div class="grid-2">
      ${renderBoolCard('Откл. адаптивный шум (--fixed-noise)', BASE.fixed_noise, "BASE.fixed_noise=this.checked;saveState()")}
      ${renderBoolCard('HDR Gain Map (--gainmap)', BASE.gainmap, "BASE.gainmap=this.checked;saveState()")}
      ${renderBoolCard('Сохранять _work (--keep-intermediate)', BASE.keep_intermediate, "BASE.keep_intermediate=this.checked;saveState()")}
    </div>

    <div class="group-title">Ручные дополнения (опционально)</div>
    <div class="ctrl">
      <label class="ctrl-label">Доп. строки для esd4d tunables и путь --build</label>
      <textarea style="margin-top:6px;min-height:58px;font-family:var(--mono);font-size:12px" placeholder="key=value" oninput="BASE.tunables=this.value;saveState()">${esc(BASE.tunables)}</textarea>
      <input type="text" style="margin-top:6px" value="${esc(BASE.build)}" placeholder="Каталог сборки (пусто = build/esd4d)" oninput="BASE.build=this.value;saveState()">
    </div>
  `;
}

function renderBoolCard(label, checked, onchangeJs) {
  return `
    <div class="ctrl" style="display:flex;justify-content:space-between;align-items:center;gap:10px">
      <div class="ctrl-label">${label}</div>
      <label class="switch"><input type="checkbox" ${checked ? 'checked' : ''} onchange="${onchangeJs}"><span class="slider-sw"></span></label>
    </div>`;
}

function esc(s) {
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function renderActiveTab() {
  const box = document.getElementById('tab_body');
  const q = document.getElementById('search').value.trim().toLowerCase();

  if (activeTab === '__io__' && !q && !onlyModified) {
    renderIOTab(box);
    return;
  }

  let list = SCHEMA.fields;
  if (q || onlyModified) {
    list = list.filter(f => {
      if (onlyModified && !(f.key in VALUES)) return false;
      if (q) {
        const hay = `${f.title} ${f.name} ${f.key} ${f.category} ${f.description}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  } else {
    list = list.filter(f => fieldTabId(f.category) === activeTab);
  }

  if (!list.length) {
    box.innerHTML = `<div class="empty-preview">${SCHEMA.fields.length ? 'Ничего не найдено по фильтру' : 'Схема настроек ещё не загружена'}</div>`;
    return;
  }

  const sections = {};
  for (const f of list) {
    const sec = `${f.category} · ${f.group}`;
    (sections[sec] = sections[sec] || []).push(f);
  }

  let html = '';
  for (const [sec, items] of Object.entries(sections)) {
    html += `<div class="group-title">${esc(sec)}</div>`;
    for (const f of items) {
      const mod = f.key in VALUES;
      const val = mod ? VALUES[f.key] : f.default;
      const targetTag = f.target === 'esd4d' ? 'ESD4D' : 'POST';

      let controlHtml = '';
      if (f.type === 'BOOLEAN') {
        controlHtml = `<label class="switch"><input type="checkbox" ${val ? 'checked' : ''} onchange="onFieldChange('${f.key}', this.checked)"><span class="slider-sw"></span></label>`;
      } else if (f.type === 'CHOICE') {
        const opts = f.choices.map(c => `<option value="${esc(c.value)}" ${String(val)===String(c.value)?'selected':''}>${esc(c.label)} (${esc(c.value)})</option>`).join('');
        controlHtml = `<div style="margin-top:8px"><select onchange="onFieldChange('${f.key}', this.value)">${opts}</select></div>`;
      } else if (f.type === 'INTEGER' || f.type === 'DECIMAL') {
        controlHtml = `
          <div class="slider-row">
            <input type="range" min="${f.min}" max="${f.max}" step="${f.step}" value="${val}"
              oninput="onSliderInput('${f.key}', this.value)">
            <input type="number" class="num-box" min="${f.min}" max="${f.max}" step="${f.step}" value="${val}"
              onchange="onFieldChange('${f.key}', this.value)">
          </div>`;
      } else {
        controlHtml = `<div style="margin-top:8px"><input type="text" value="${esc(val)}" placeholder="Путь к файлу..." onchange="onFieldChange('${f.key}', this.value)"></div>`;
      }

      if (f.type === 'BOOLEAN') {
        html += `
          <div class="ctrl ${mod ? 'modified' : ''}" data-key="${f.key}">
            <div class="ctrl-head">
              <div>
                <div class="ctrl-label">${esc(f.title)}</div>
                <div class="ctrl-meta"><span class="tag-pill">${targetTag}</span><span class="ctrl-key">${esc(f.key)}</span></div>
              </div>
              <div style="display:flex;align-items:center;gap:8px">
                <button class="reset-btn" title="Сбросить к ${esc(f.default)}" onclick="resetField('${f.key}')">↺</button>
                ${controlHtml}
              </div>
            </div>
            ${f.description ? `<p class="ctrl-desc">${esc(f.description)}</p>` : ''}
          </div>`;
      } else {
        html += `
          <div class="ctrl ${mod ? 'modified' : ''}" data-key="${f.key}">
            <div class="ctrl-head">
              <div>
                <div class="ctrl-label">${esc(f.title)}</div>
                <div class="ctrl-meta"><span class="tag-pill">${targetTag}</span><span class="ctrl-key">${esc(f.key)}</span></div>
              </div>
              <button class="reset-btn" title="Сбросить к ${esc(f.default)}" onclick="resetField('${f.key}')">↺</button>
            </div>
            ${controlHtml}
            ${f.description ? `<p class="ctrl-desc">${esc(f.description)}</p>` : ''}
          </div>`;
      }
    }
  }
  box.innerHTML = html;
}

function getField(key) { return SCHEMA.fields.find(f => f.key === key); }
function onSliderInput(key, val) {
  const f = getField(key);
  if (f) setFieldVal(key, val, f);
}
function onFieldChange(key, val) {
  const f = getField(key);
  if (f) setFieldVal(key, val, f);
}

async function loadSchema(refresh = false) {
  const badge = document.getElementById('schema_badge');
  badge.textContent = refresh ? 'Обновление из PhotonCamera…' : 'Загрузка схемы…';
  try {
    const r = await fetch(refresh ? '/api/schema/refresh' : '/api/schema', { method: refresh ? 'POST' : 'GET' });
    SCHEMA = await r.json();
    for (const s of getMainSliders()) {
      if (BASE[s.id] === undefined || BASE[s.id] === '' || BASE[s.id] === null) {
        BASE[s.id] = s.default;
      }
    }
    if (SCHEMA.fields && SCHEMA.fields.length) {
      badge.textContent = `Photon ${SCHEMA.sha.slice(0,7)} · ${ getMainSliders().length } осн. + ${SCHEMA.fields.length} tunable (${SCHEMA.source})`;
    } else {
      badge.textContent = `Схема не загружена (${SCHEMA.error || 'нет сети'})`;
    }
  } catch (e) {
    badge.textContent = 'Ошибка загрузки схемы';
  }
  updateModCount();
  renderActiveTab();
}
function refreshSchema() { loadSchema(true); }

async function loadBursts() {
  try {
    BURSTS = await (await fetch('/api/bursts')).json();
    if (BURSTS.length && (!BASE.burst_pick || !BURSTS.some(b => b.path === BASE.burst_pick))) {
      BASE.burst_pick = BURSTS[0].path;
    }
  } catch (e) {}
}

function collectPayload() {
  const esd4d_tunables = {};
  const post_prefs = {};
  for (const [key, val] of Object.entries(VALUES)) {
    const f = getField(key);
    if (!f) continue;
    let strVal = String(val);
    if (f.type === 'BOOLEAN') strVal = val ? 'true' : 'false';
    if (f.target === 'esd4d') esd4d_tunables[key] = strVal;
    else post_prefs[key] = strVal;
  }
  const payload = {
    burst: BASE.burst || BASE.burst_pick,
    out: BASE.out, motion: BASE.motion,
    cfa: BASE.cfa, rotation: BASE.rotation,
    noise_s: BASE.noise_s, noise_o: BASE.noise_o,
    noise_profile_occurrence: BASE.noise_profile_occurrence,
    fixed_noise: BASE.fixed_noise, gainmap: BASE.gainmap,
    keep_intermediate: BASE.keep_intermediate,
    tunables: BASE.tunables, build: BASE.build,
    esd4d_tunables, post_prefs
  };
  for (const s of getMainSliders()) {
    payload[s.id] = BASE[s.id];
  }
  return payload;
}

async function runPipeline() {
  if (busy) return;
  busy = true;
  const st = document.getElementById('status');
  st.className = '';
  st.textContent = 'Запуск…';
  document.getElementById('run').disabled = true;
  document.getElementById('log').textContent = '';
  document.getElementById('cmd').textContent = '…';

  let j;
  try {
    const r = await fetch('/api/run', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(collectPayload())
    });
    j = await r.json();
  } catch (e) { j = { ok: false, error: String(e) }; }

  if (!j.ok) {
    st.className = 'err';
    st.textContent = 'Ошибка: ' + j.error;
    document.getElementById('cmd').textContent = '—';
    busy = false;
    document.getElementById('run').disabled = false;
    return;
  }
  document.getElementById('cmd').textContent = j.cmd;
  poll();
}

async function poll() {
  let s;
  try { s = await (await fetch('/api/status')).json(); }
  catch (e) { setTimeout(poll, 1000); return; }

  const logEl = document.getElementById('log');
  logEl.textContent = s.log || '(пусто)';
  logEl.scrollTop = logEl.scrollHeight;

  const st = document.getElementById('status');
  if (s.running) {
    st.className = '';
    st.textContent = `Обработка… ${s.elapsed_s} с`;
    setTimeout(poll, 700);
    return;
  }
  if (s.code === 0) {
    st.className = 'ok';
    st.textContent = `Готово за ${s.elapsed_s} с`;
    showResults(s.files, s.exif);
  } else {
    st.className = 'err';
    st.textContent = `Ошибка (код ${s.code})`;
  }
  busy = false;
  document.getElementById('run').disabled = false;
}

function showResults(files, exifText) {
  const box = document.getElementById('results');
  const exifPanel = document.getElementById('exif_panel');
  const exifBox = document.getElementById('exif_box');
  box.innerHTML = '';
  if (exifText) {
    exifBox.textContent = exifText;
    exifPanel.style.display = 'block';
  } else {
    exifPanel.style.display = 'none';
  }
  if (!files || !files.length) {
    box.innerHTML = '<div class="empty-preview">Выходные файлы не найдены</div>';
    return;
  }
  const links = document.createElement('div');
  links.className = 'file-links';
  for (const f of files) {
    const url = '/api/file?n=' + encodeURIComponent(f) + '&t=' + Date.now();
    if (/\.(jpe?g|png)$/i.test(f)) {
      const img = document.createElement('img');
      img.className = 'preview-img';
      img.src = url;
      img.title = 'Нажмите, чтобы открыть в новой вкладке в полном размере';
      img.onclick = () => window.open(url, '_blank');
      box.appendChild(img);
    }
    const a = document.createElement('a');
    a.className = 'file-chip';
    a.href = url; a.download = f;
    a.textContent = '⬇ ' + f;
    links.appendChild(a);
  }
  box.appendChild(links);
}

(async function init() {
  await loadState();
  await refreshPresetsList();
  await loadBursts();
  await loadSchema(false);
})();
</script>
</body></html>
"""


# ---------------------------------------------------------------- handler --

CTYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".json": "application/json", ".txt": "text/plain; charset=utf-8",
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

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            return self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        if u.path == "/api/schema":
            return self._json(get_schema(force_refresh=False))
        if u.path == "/api/state":
            return self._json(load_last_state())
        if u.path == "/api/presets":
            return self._json(list_presets())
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
        self._send(200, path.read_bytes(), CTYPES.get(path.suffix.lower(), "application/octet-stream"))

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
    print(f"Пресеты сохраняются в: {PRESETS_DIR}")
    print("Остановить: Ctrl+C")
    threading.Thread(target=lambda: (time.sleep(0.2), webbrowser.open(url)), daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    main()