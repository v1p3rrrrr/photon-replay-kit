"""Lightweight cross-platform CPU, RAM, and VRAM telemetry using stdlib / OS tools only."""
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

_lock = threading.Lock()
_prev_cpu = None
_cache_lock = threading.Lock()
_cached_at = 0.0
_cached_metrics = None
_nvidia_smi_checked = False
_nvidia_smi_path = None


def _read_cpu_pct():
    global _prev_cpu
    try:
        if os.name == "nt":
            from ctypes import wintypes

            class FILETIME(ctypes.Structure):
                _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

            idle_ft, kernel_ft, user_ft = FILETIME(), FILETIME(), FILETIME()
            if not ctypes.windll.kernel32.GetSystemTimes(
                ctypes.byref(idle_ft), ctypes.byref(kernel_ft), ctypes.byref(user_ft)
            ):
                return None
            to_int = lambda ft: (ft.dwHighDateTime << 32) | ft.dwLowDateTime
            idle = to_int(idle_ft)
            total = to_int(kernel_ft) + to_int(user_ft)  # kernel includes idle
        else:
            stat_p = Path("/proc/stat")
            if not stat_p.is_file():
                return None
            parts = stat_p.read_text(encoding="utf-8", errors="ignore").splitlines()[0].split()
            vals = [int(x) for x in parts[1:]]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            total = sum(vals)

        with _lock:
            prev = _prev_cpu
            _prev_cpu = (idle, total)
        if prev is None:
            return None
        d_total = total - prev[1]
        d_idle = idle - prev[0]
        if d_total <= 0:
            return None
        pct = 100.0 * (d_total - d_idle) / float(d_total)
        return round(max(0.0, min(100.0, pct)), 1)
    except Exception:
        return None


def _read_ram_gb():
    try:
        if os.name == "nt":
            from ctypes import wintypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", wintypes.DWORD),
                    ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_uint64),
                    ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64),
                    ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64),
                    ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64),
                ]

            mem = MEMORYSTATUSEX()
            mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                return None, None
            gb = 1024.0 ** 3
            total = round(mem.ullTotalPhys / gb, 1)
            used = round((mem.ullTotalPhys - mem.ullAvailPhys) / gb, 1)
            return used, total

        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            vals = {}
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    num = v.strip().split()[0]
                    if num.isdigit():
                        vals[k] = int(num)
            if "MemTotal" in vals:
                total_kb = vals["MemTotal"]
                avail_kb = vals.get("MemAvailable", vals.get("MemFree", 0))
                kb_to_gb = 1024.0 * 1024.0
                return round((total_kb - avail_kb) / kb_to_gb, 1), round(total_kb / kb_to_gb, 1)
    except Exception:
        pass
    return None, None


def _find_nvidia_smi():
    global _nvidia_smi_checked, _nvidia_smi_path
    if _nvidia_smi_checked:
        return _nvidia_smi_path
    _nvidia_smi_checked = True
    cand = shutil.which("nvidia-smi")
    if not cand and os.name == "nt":
        for p in (
            Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe",
            Path(r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"),
        ):
            if p.is_file():
                cand = str(p)
                break
    _nvidia_smi_path = cand
    return cand


def _read_vram_nvidia():
    smi = _find_nvidia_smi()
    if not smi:
        return None
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.run(
            [smi, "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=flags, timeout=1.5,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        line = proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3:
            used_mb = float(parts[1])
            total_mb = float(parts[2])
            return {
                "used_gb": round(used_mb / 1024.0, 2),
                "total_gb": round(total_mb / 1024.0, 2),
                "gpu": parts[0],
                "source": "nvidia-smi",
            }
    except Exception:
        pass
    return None


def _read_vram_linux_drm():
    try:
        for card in sorted(Path("/sys/class/drm").glob("card*/device")):
            used_p = card / "mem_info_vram_used"
            total_p = card / "mem_info_vram_total"
            if used_p.is_file() and total_p.is_file():
                used_b = int(used_p.read_text().strip())
                total_b = int(total_p.read_text().strip())
                if total_b > 0:
                    gb = 1024.0 ** 3
                    return {
                        "used_gb": round(used_b / gb, 2),
                        "total_gb": round(total_b / gb, 2),
                        "gpu": card.parent.name,
                        "source": "sysfs",
                    }
    except Exception:
        pass
    return None


def _read_vram_windows_pdh():
    """Cross-vendor (AMD / Intel / NVIDIA) WDDM dedicated VRAM usage via Windows PDH + registry."""
    if os.name != "nt":
        return None
    try:
        import winreg
        from ctypes import wintypes

        class _PDH_VAL_UNION(ctypes.Union):
            _fields_ = [
                ("longValue", ctypes.c_long),
                ("doubleValue", ctypes.c_double),
                ("largeValue", ctypes.c_int64),
                ("AnsiStringValue", ctypes.c_char_p),
                ("WideStringValue", ctypes.c_wchar_p),
            ]

        class PDH_FMT_COUNTERVALUE(ctypes.Structure):
            _fields_ = [("CStatus", wintypes.DWORD), ("value", _PDH_VAL_UNION)]

        class PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
            _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", PDH_FMT_COUNTERVALUE)]

        pdh = ctypes.windll.pdh
        query = ctypes.c_void_p()
        counter = ctypes.c_void_p()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)) != 0:
            return None
        used_bytes = None
        try:
            if pdh.PdhAddEnglishCounterW(query, r"\GPU Adapter Memory(*)\Dedicated Usage", 0, ctypes.byref(counter)) != 0:
                return None
            if pdh.PdhCollectQueryData(query) != 0:
                return None
            buf_size = wintypes.DWORD(0)
            item_cnt = wintypes.DWORD(0)
            pdh.PdhGetFormattedCounterArrayW(counter, 0x00000400, ctypes.byref(buf_size), ctypes.byref(item_cnt), None)
            if buf_size.value > 0:
                buf = ctypes.create_string_buffer(buf_size.value)
                items = ctypes.cast(buf, ctypes.POINTER(PDH_FMT_COUNTERVALUE_ITEM_W))
                if pdh.PdhGetFormattedCounterArrayW(counter, 0x00000400, ctypes.byref(buf_size), ctypes.byref(item_cnt), items) == 0:
                    vals = [
                        items[i].FmtValue.value.largeValue
                        for i in range(item_cnt.value)
                        if items[i].FmtValue.CStatus in (0, 1) and items[i].FmtValue.value.largeValue >= 0
                    ]
                    if vals:
                        used_bytes = max(vals)
        finally:
            pdh.PdhCloseQuery(query)

        if used_bytes is None:
            return None

        total_bytes = 0
        gpu_name = ""
        cls_key = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, cls_key) as root_k:
                i = 0
                while True:
                    try:
                        sub_name = winreg.EnumKey(root_k, i)
                        i += 1
                    except OSError:
                        break
                    if not sub_name.isdigit():
                        continue
                    try:
                        with winreg.OpenKey(root_k, sub_name) as sub_k:
                            raw_mem, _ = winreg.QueryValueEx(sub_k, "HardwareInformation.qwMemorySize")
                            mem_b = int.from_bytes(raw_mem, "little") if isinstance(raw_mem, (bytes, bytearray)) else int(raw_mem)
                            if mem_b > total_bytes:
                                total_bytes = mem_b
                                try:
                                    desc, _ = winreg.QueryValueEx(sub_k, "DriverDesc")
                                    gpu_name = str(desc)
                                except OSError:
                                    pass
                    except OSError:
                        continue
        except OSError:
            pass

        gb = 1024.0 ** 3
        if total_bytes <= 0:
            return None
        return {
            "used_gb": round(used_bytes / gb, 2),
            "total_gb": round(total_bytes / gb, 2),
            "gpu": gpu_name,
            "source": "pdh",
        }
    except Exception:
        return None


def _read_vram():
    v = _read_vram_nvidia()
    if v:
        return v
    if os.name == "nt":
        return _read_vram_windows_pdh()
    return _read_vram_linux_drm()


def get_sys_metrics(force=False):
    global _cached_at, _cached_metrics
    now = time.time()
    if not force:
        with _cache_lock:
            if _cached_metrics is not None and (now - _cached_at) < 1.2:
                return _cached_metrics

    cpu_pct = _read_cpu_pct()
    if cpu_pct is None:
        # First sample initializes baseline; wait briefly only on forced calls
        if force:
            time.sleep(0.15)
            cpu_pct = _read_cpu_pct()
    ram_used, ram_total = _read_ram_gb()
    vram = _read_vram()

    data = {
        "cpu_pct": cpu_pct,
        "ram_used_gb": ram_used,
        "ram_total_gb": ram_total,
        "vram_used_gb": vram["used_gb"] if vram else None,
        "vram_total_gb": vram["total_gb"] if vram else None,
        "gpu_name": vram["gpu"] if vram else "",
    }
    with _cache_lock:
        _cached_at = time.time()
        _cached_metrics = data
    return data


def format_sys_metrics(m=None):
    if m is None:
        m = get_sys_metrics(force=True)
    parts = []
    if m.get("cpu_pct") is not None:
        parts.append(f"CPU {m['cpu_pct']}%")
    if m.get("ram_used_gb") is not None and m.get("ram_total_gb") is not None:
        parts.append(f"RAM {m['ram_used_gb']}/{m['ram_total_gb']} GB")
    if m.get("vram_used_gb") is not None and m.get("vram_total_gb") is not None:
        parts.append(f"VRAM {m['vram_used_gb']}/{m['vram_total_gb']} GB")
    return ", ".join(parts) if parts else "n/a"