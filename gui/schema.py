"""Dynamic schema discovery directly from PhotonCamera sources (local or GitHub HEAD)."""
import ast
from concurrent.futures import ThreadPoolExecutor
import json
import re
import urllib.request
import xml.etree.ElementTree as ET

from . import KIT
from .upstream_check import inspect_tree_entries

SCHEMA_CACHE = KIT / "build" / "esd4d" / "tunables_schema.json"

MAIN_SLIDER_SPECS = [
    ("@string/pref_noise_seekbar_key",      "denoise_strength", "--denoise-strength", "POST",  "Сила шумоподавления", -6.0, 4.0, 0.1,  0.0),
    ("@string/pref_merge_seekbar_key",      "merge_strength",   "--merge-strength",   "ESD4D", "Сила слияния шума",   -4.0, 8.0, 0.1,  0.0),
    ("@string/pref_sharpness_seekbar_key",  "sharpness",        "--sharpness",        "POST",  "Резкость",            -0.2, 1.0, 0.05, 0.20),
    ("@string/pref_saturation_seekbar_key", "saturation",       "--saturation",       "POST",  "Насыщенность",         0.0, 3.0, 0.1,  1.0),
    ("@string/pref_contrast_seekbar_key",   "contrast",         "--contrast",         "POST",  "Контраст",             0.0, 3.0, 0.1,  0.0),
    ("@string/pref_shadows_seekbar_key",    "shadows",          "--shadows",          "POST",  "Тени",                -1.0, 2.0, 0.1,  0.0),
]

IGNORED_HDRX_SLIDERS = {
    "@string/pref_expocompensation_seekbar_key",
    "@string/pref_compressor_seekbar_key",
}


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
    warnings = []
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

            for cat in root.iter("PreferenceCategory"):
                if cat.attrib.get(f"{ns_a}key") == "@string/pref_category_hdrx_key":
                    for child in cat:
                        if child.tag.endswith("UniversalSeekBarPreference"):
                            ck = child.attrib.get(f"{ns_a}key") or ""
                            if ck and ck not in by_xml_key and ck not in IGNORED_HDRX_SLIDERS:
                                warnings.append(f"Новый слайдер в HDRX меню (preferences.xml): {ck}")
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
    return result, warnings


def strip_cpp_comments(text):
    pattern = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*[\s\S]*?\*/')
    no_comments = pattern.sub(lambda m: m.group(0) if m.group(0).startswith('"') else " ", text)
    return re.sub(r"(?m)^[ \t]*#.*(?:\\\r?\n.*)*", " ", no_comments)


def find_matching_delim(text, open_idx, open_ch, close_ch):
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
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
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
        end = find_matching_delim(text, m.end() - 1, "{", "}")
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


def parse_tunables_from_cpp(source_text, target, warnings=None):
    head = source_text.split("#ifndef PHOTON_DISCOVER_TUNABLES")[0]
    if "TUNABLE" not in head:
        return []
    clean = strip_cpp_comments(head)

    if warnings is not None:
        known_macros = {"TUNABLE", "TUNABLE_OPTION", "TUNABLE_FILE", "TUNABLE_GROUP", "TUNABLE_VALUE", "TUNABLE_LABEL"}
        for um in re.finditer(r"\b(TUNABLE_\w+)\s*\(", clean):
            if um.group(1) not in known_macros:
                warnings.append(f"Неизвестный макрос {um.group(1)} в {target}")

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
        brace_close = find_matching_delim(clean, brace_open, "{", "}")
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
            p_close = find_matching_delim(body, p_open, "(", ")")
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
                if warnings is not None:
                    warnings.append(f"Неподдерживаемый C++ тип '{cpp_type}' у {java_name}.{field_name}")
                continue

            fields.append(item)
    return fields


def discover_from_local():
    from .upstream_check import git_head_sha, git_tree_entries

    photon_root = KIT / "PhotonCamera" / "app" / "src" / "main"
    cpp_root = photon_root / "cpp"
    if not cpp_root.is_dir():
        return None
    fields, warnings = [], []
    for sub, target in (("esd4d", "esd4d"), ("postpipeline", "post")):
        sub_dir = cpp_root / sub
        if not sub_dir.is_dir():
            continue
        for p in sorted(sub_dir.rglob("*")):
            if p.suffix in (".cpp", ".hpp") and not any(x in p.parts for x in ("tools", "tests", "cmake")):
                txt = p.read_text(encoding="utf-8", errors="ignore")
                if "TUNABLE" in txt:
                    fields.extend(parse_tunables_from_cpp(txt, target, warnings))
    if not fields:
        return None

    res_root = photon_root / "res"
    prefs_xml = (res_root / "xml" / "preferences.xml").read_text(encoding="utf-8", errors="ignore") if (res_root / "xml" / "preferences.xml").is_file() else ""
    defs_xml = (res_root / "values" / "default_prefs.xml").read_text(encoding="utf-8", errors="ignore") if (res_root / "values" / "default_prefs.xml").is_file() else ""
    strs_xml = (res_root / "values" / "strings.xml").read_text(encoding="utf-8", errors="ignore") if (res_root / "values" / "strings.xml").is_file() else ""
    main_sliders, xml_warnings = parse_main_sliders_from_xml(prefs_xml, defs_xml, strs_xml)
    warnings.extend(xml_warnings)

    sha = "local"
    if (KIT / "PhotonCamera" / ".git").exists():
        try:
            sha = git_head_sha(KIT / "PhotonCamera")
            entries = git_tree_entries(KIT / "PhotonCamera")
            cmake_texts = [
                p.read_text(encoding="utf-8", errors="ignore")
                for p in (cpp_root / "esd4d" / "CMakeLists.txt", cpp_root / "postpipeline" / "CMakeLists.txt")
                if p.is_file()
            ]
            audit = inspect_tree_entries(entries, cmake_texts)
            warnings.extend(audit["warnings"])
        except Exception:
            pass

    return {
        "sha": sha,
        "source": "local:PhotonCamera",
        "fields": fields,
        "main_sliders": main_sliders,
        "warnings": list(dict.fromkeys(warnings)),
    }


def discover_from_github():
    head_req = urllib.request.Request(
        "https://api.github.com/repos/eszdman/PhotonCamera/commits/HEAD",
        headers={"User-Agent": "photon-replay-kit"},
    )
    with urllib.request.urlopen(head_req, timeout=15) as resp:
        sha = json.loads(resp.read().decode("utf-8"))["sha"]

    tree_url = f"https://api.github.com/repos/eszdman/PhotonCamera/git/trees/{sha}?recursive=1"
    tree_req = urllib.request.Request(tree_url, headers={"User-Agent": "photon-replay-kit"})
    with urllib.request.urlopen(tree_req, timeout=15) as resp:
        tree = json.loads(resp.read().decode("utf-8"))["tree"]

    def fetch_raw(rel_path):
        url = f"https://raw.githubusercontent.com/eszdman/PhotonCamera/{sha}/{rel_path}"
        r_req = urllib.request.Request(url, headers={"User-Agent": "photon-replay-kit"})
        with urllib.request.urlopen(r_req, timeout=15) as r:
            return r.read().decode("utf-8", "ignore")

    cpp_jobs = []
    extra_paths = []
    extra_targets = {
        "app/src/main/res/xml/preferences.xml",
        "app/src/main/res/values/default_prefs.xml",
        "app/src/main/res/values/strings.xml",
        "app/src/main/cpp/esd4d/CMakeLists.txt",
        "app/src/main/cpp/postpipeline/CMakeLists.txt",
    }
    for entry in tree:
        p = entry["path"]
        if p in extra_targets:
            extra_paths.append(p)
        elif p.endswith((".cpp", ".hpp")) and not any(x in p for x in ("/tools/", "/tests/", "/cmake/")):
            if p.startswith("app/src/main/cpp/esd4d/"):
                cpp_jobs.append((p, "esd4d"))
            elif p.startswith("app/src/main/cpp/postpipeline/"):
                cpp_jobs.append((p, "post"))

    def load_cpp(job):
        path_str, target = job
        txt = fetch_raw(path_str)
        w = []
        f = parse_tunables_from_cpp(txt, target, w) if "TUNABLE" in txt else []
        return f, w

    fields, warnings = [], []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for chunk, w in pool.map(load_cpp, cpp_jobs):
            fields.extend(chunk)
            warnings.extend(w)
        extra_contents = dict(zip(extra_paths, pool.map(fetch_raw, extra_paths)))

    prefs_xml = extra_contents.get("app/src/main/res/xml/preferences.xml", "")
    defs_xml = extra_contents.get("app/src/main/res/values/default_prefs.xml", "")
    strs_xml = extra_contents.get("app/src/main/res/values/strings.xml", "")
    main_sliders, xml_warnings = parse_main_sliders_from_xml(prefs_xml, defs_xml, strs_xml)
    warnings.extend(xml_warnings)

    cmake_texts = [
        extra_contents[p]
        for p in ("app/src/main/cpp/esd4d/CMakeLists.txt", "app/src/main/cpp/postpipeline/CMakeLists.txt")
        if p in extra_contents
    ]
    audit = inspect_tree_entries(tree, cmake_texts)
    warnings.extend(audit["warnings"])

    return {
        "sha": sha,
        "source": f"github:{sha[:8]}",
        "fields": fields,
        "main_sliders": main_sliders,
        "warnings": list(dict.fromkeys(warnings)),
    }


def get_schema(force_refresh=False):
    if not force_refresh and SCHEMA_CACHE.is_file():
        try:
            cached = json.loads(SCHEMA_CACHE.read_text(encoding="utf-8"))
            if cached.get("fields") and cached.get("main_sliders") and "warnings" in cached:
                return cached
        except Exception:
            pass

    schema = discover_from_local()
    if not schema:
        try:
            schema = discover_from_github()
        except Exception as exc:
            if SCHEMA_CACHE.is_file():
                cached = json.loads(SCHEMA_CACHE.read_text(encoding="utf-8"))
                cached.setdefault("main_sliders", default_main_sliders())
                cached.setdefault("warnings", [])
                cached["warning"] = f"Используется оффлайн-кэш ({exc})"
                return cached
            return {
                "sha": "",
                "source": "unavailable",
                "fields": [],
                "main_sliders": default_main_sliders(),
                "warnings": [],
                "error": str(exc),
            }

    SCHEMA_CACHE.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA_CACHE.write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    return schema