"""Exact Python port of PhotonCamera's DynamicNoiseStore.java for adaptive_noise_model lookup."""
import json
import math
from pathlib import Path
import re

MIN_CONFIDENCE = 0.80
MAX_WINDOW = 10
TOP_SAMPLES = 5
LEGACY_VERSION = 8
CURRENT_VERSION = 9


def parse_physical_id(camera_id):
    """Parse Android physicalID from camera_id string like '2' or '0-2' (Parameters.java)."""
    if camera_id is None:
        return None
    text = str(camera_id).strip()
    if not text:
        return None
    if "-" in text:
        text = text.split("-")[-1].strip()
    return int(text) if re.fullmatch(r"-?\d+", text) else None


def _iso_bin(iso, base_iso):
    if iso <= 0:
        iso = base_iso
    if base_iso <= 0:
        base_iso = iso
    val = math.log(float(iso) / float(base_iso)) / math.log(2.0)
    # Match Java's Math.round(double): floor(x + 0.5)
    return int(math.floor(val + 0.5))


def _valid_sample(sample):
    if not isinstance(sample, dict):
        return False
    try:
        iso = int(sample["iso"])
        s = float(sample["s"])
        o = float(sample["o"])
        conf = float(sample["confidence"])
    except (KeyError, TypeError, ValueError):
        return False
    return (
        iso > 0
        and math.isfinite(s) and math.isfinite(o) and math.isfinite(conf)
        and s > 0.0 and o >= 0.0
        and MIN_CONFIDENCE <= conf <= 1.0
    )


def _profile_supported(dto):
    if not isinstance(dto, dict):
        return False
    ver = dto.get("version")
    w = int(dto.get("rawWidth") or 0)
    h = int(dto.get("rawHeight") or 0)
    samples = dto.get("samples")
    if not isinstance(samples, list) or not samples:
        return False
    return (ver == CURRENT_VERSION and w > 0 and h > 0) or (ver == LEGACY_VERSION and w == 0 and h == 0)


def load_profiles(store_path):
    """Load adaptive_noise_model profile list from a PCAM_BKP_*.json or _phone_base.json file."""
    path = Path(store_path)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, list):
        return [p for p in data if _profile_supported(p)]
    if isinstance(data, dict) and isinstance(data.get("adaptive_noise_model"), list):
        return [p for p in data["adaptive_noise_model"] if _profile_supported(p)]
    return []


def select_profile(profiles, width, height, physical_id=None, binned=False):
    """Auto-select the matching DynamicNoiseStore profile by (physicalID, rawWidth, rawHeight, binned)."""
    candidates = [p for p in profiles if bool(p.get("binned", False)) == bool(binned)]
    if not candidates:
        return None

    if physical_id is not None:
        # 1. Exact v9 match: physicalID + resolution
        for p in candidates:
            if (p.get("version") == CURRENT_VERSION
                    and int(p.get("physicalID", -999)) == physical_id
                    and int(p.get("rawWidth", 0)) == width
                    and int(p.get("rawHeight", 0)) == height):
                return p
        # 2. Legacy v8 match: physicalID only
        for p in candidates:
            if p.get("version") == LEGACY_VERSION and int(p.get("physicalID", -999)) == physical_id:
                return p

    # 3. Fallback when CameraID is absent: unique resolution match
    res_matches = [
        p for p in candidates
        if p.get("version") == CURRENT_VERSION
        and int(p.get("rawWidth", 0)) == width
        and int(p.get("rawHeight", 0)) == height
    ]
    if len(res_matches) == 1:
        return res_matches[0]
    return None


def estimate_from_profile(profile, target_iso):
    """Compute DynamicNoiseStore.getEstimate(profile, targetIso)."""
    if not profile or not target_iso or target_iso <= 0:
        return None
    valid = [s for s in profile.get("samples", []) if _valid_sample(s)]
    if not valid:
        return None

    base_iso = min(int(s["iso"]) for s in valid)
    bins = {}
    for sample in valid:
        b_idx = _iso_bin(int(sample["iso"]), base_iso)
        window = bins.setdefault(b_idx, [])
        key = sample.get("key")
        existing_idx = next((i for i, x in enumerate(window) if x.get("key") == key), -1)
        if existing_idx >= 0:
            if float(sample["confidence"]) > float(window[existing_idx]["confidence"]):
                window[existing_idx] = sample
        else:
            if len(window) == MAX_WINDOW:
                window.pop(0)
            window.append(sample)

    target_bin = bins.get(_iso_bin(int(target_iso), base_iso))
    if not target_bin:
        return None

    ranked = sorted(target_bin, key=lambda x: float(x["confidence"]), reverse=True)
    cutoff = float(ranked[min(TOP_SAMPLES, len(ranked)) - 1]["confidence"])
    weight = shot = offset = 0.0
    for sample in ranked:
        conf = float(sample["confidence"])
        if conf < cutoff:
            break
        ratio = float(target_iso) / float(sample["iso"])
        shot += conf * (float(sample["s"]) * ratio)
        offset += conf * (float(sample["o"]) * ratio * ratio)
        weight += conf

    if weight <= 0.0:
        return None

    return {
        "s": shot / weight,
        "o": offset / weight,
        "physical_id": int(profile.get("physicalID", -1)),
        "raw_width": int(profile.get("rawWidth") or 0),
        "raw_height": int(profile.get("rawHeight") or 0),
        "bin_samples": len(target_bin),
        "total_samples": len(valid),
    }


def lookup_noise_prior(store_path, width, height, target_iso, camera_id=None, binned=False):
    """High-level helper: load store, match lens profile, and return noise estimate at target_iso."""
    profiles = load_profiles(store_path)
    if not profiles:
        return None
    pid = parse_physical_id(camera_id)
    profile = select_profile(profiles, width, height, physical_id=pid, binned=binned)
    if not profile:
        return None
    return estimate_from_profile(profile, target_iso)