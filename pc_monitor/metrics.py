"""采集本机硬件信息：优先使用 LibreHardwareMonitor（PyLibreHardwareMonitor），否则回退 psutil / nvidia-ml。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import psutil

Source = Literal["lhm", "basic"]


@dataclass
class HardwareSnapshot:
    """一帧监控数据；字段在 basic 模式下可能为 None。"""

    source: Source

    cpu_percent: float
    cpu_temp_c: float | None = None
    cpu_clock_mhz: float | None = None

    mem_percent: float = 0.0
    mem_used_gb: float = 0.0
    mem_total_gb: float = 0.0

    disk_c_percent: float | None = None

    gpu_name: str | None = None
    gpu_load_percent: float | None = None
    gpu_temp_c: float | None = None
    gpu_clock_mhz: float | None = None
    gpu_mem_clock_mhz: float | None = None
    gpu_fan_rpm: float | None = None
    gpu_power_w: float | None = None
    gpu_mem_used_mb: float | None = None
    gpu_mem_total_mb: float | None = None

    # 各硬盘/SSD 温度 [(简短名, °C), ...]
    storage_temps: list[tuple[str, float]] = field(default_factory=list)


_lhm_computer: Any = None
_lhm_failed: bool = False


def _get_lhm():
    """懒加载 LHM；失败则缓存为不可用。"""
    global _lhm_computer, _lhm_failed
    if _lhm_failed:
        return None
    if _lhm_computer is not None:
        return _lhm_computer
    try:
        from PyLibreHardwareMonitor import Computer  # type: ignore[import-untyped]
    except ImportError:
        _lhm_failed = True
        return None
    try:
        comp = Computer()
        if not getattr(comp, "load_sucess", False):
            _lhm_failed = True
            return None
        _lhm_computer = comp
        return comp
    except Exception:
        _lhm_failed = True
        return None


def _num(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _extract_cpu(cpu_tree: dict) -> tuple[float | None, float | None, float | None]:
    """返回 (总占用%, 代表温度°C, 最高核心频率 MHz)。"""
    total_load = None
    best_temp = None
    best_clock = None
    for _name, sections in cpu_tree.items():
        load_sec = sections.get("Load") or {}
        t = _num(load_sec.get("CPU Total"))
        if t is not None:
            total_load = t
        temp_sec = sections.get("Temperature") or {}
        for key in (
            "CPU Package",
            "Core Average",
            "Core Max",
            "Package",
            "CPU CCD Max",
            "Tctl",
            "Tdie",
            "TDie",
        ):
            x = _num(temp_sec.get(key))
            if x is not None:
                best_temp = x
                break
        if best_temp is None:
            for k, v in temp_sec.items():
                if v is None:
                    continue
                kl = k.lower()
                if any(s in kl for s in ("tctl", "tdie", "ccd")) and "distance" not in kl:
                    x = _num(v)
                    if x is not None and (best_temp is None or x > best_temp):
                        best_temp = x
        if best_temp is None:
            core_temps: list[float] = []
            for k, v in temp_sec.items():
                if v is None:
                    continue
                if "Core" in k and "Distance" not in k and "TjMax" not in k:
                    x = _num(v)
                    if x is not None:
                        core_temps.append(x)
            if core_temps:
                best_temp = max(core_temps)
        clk_sec = sections.get("Clock") or {}
        clocks = [_num(v) for k, v in clk_sec.items() if v is not None and "Core" in k]
        clocks = [c for c in clocks if c is not None]
        if clocks:
            mx = max(clocks)
            if best_clock is None or mx > best_clock:
                best_clock = mx
    return total_load, best_temp, best_clock


def _extract_cpu_temp_from_motherboard(mb_tree: dict) -> float | None:
    """部分主板把 CPU / Socket 温度放在 Motherboard 节点下。"""
    if not mb_tree:
        return None
    candidates: list[float] = []
    for hw_name, sections in mb_tree.items():
        temp_sec = sections.get("Temperature") or {}
        for k, v in temp_sec.items():
            if v is None:
                continue
            blob = f"{hw_name} {k}".lower()
            if "gpu" in blob or "pch" in blob or "vrm" in blob:
                continue
            if any(s in blob for s in ("cpu", "socket", "package", "tdie", "tctl")):
                x = _num(v)
                if x is not None:
                    candidates.append(x)
    return max(candidates) if candidates else None


def _ohm_wmi_cpu_temp_c() -> float | None:
    """
    需本机运行 OpenHardwareMonitor（或带 WMI 插件的兼容工具），并暴露
    root\\OpenHardwareMonitor。无进程时自动失败，无副作用。
    """
    if os.name != "nt":
        return None
    try:
        import wmi  # type: ignore[import-untyped]
    except ImportError:
        return None
    try:
        w = wmi.WMI(namespace="root\\OpenHardwareMonitor")
        temps: list[float] = []
        for s in w.Sensor():
            try:
                st = str(getattr(s, "SensorType", "") or "")
                if "Temperature" not in st and "温度" not in st:
                    continue
                name = str(getattr(s, "Name", "") or "")
                ln = name.lower()
                if any(x in ln for x in ("gpu", "geforce", "radeon", "hdd", "ssd", "nvme", "motherboard")):
                    continue
                if not any(x in ln for x in ("cpu", "core", "package", "tctl", "tdie", "ccd", "ryzen", "intel")):
                    continue
                v = getattr(s, "Value", None)
                if v is None:
                    continue
                temps.append(float(v))
            except Exception:
                continue
        return max(temps) if temps else None
    except Exception:
        return None


def _gpu_overall_load_percent(load_sec: dict) -> float | None:
    """
    综合 GPU「占用」：与任务管理器 / NVML 的整卡利用率更接近。
    LHM 的「GPU Core」在桌面轻载时常为 0，而 D3D/显存控制器等仍有读数；
    故对 Load 中合理项取 max，并排除 Bus、Power 等非引擎占用。
    """
    if not load_sec:
        return None
    skip_sub = ("bus", "power", "board")
    vals: list[float] = []
    for key, val in load_sec.items():
        lk = key.lower()
        if any(s in lk for s in skip_sub):
            continue
        x = _num(val)
        if x is None:
            continue
        vals.append(x)
    return max(vals) if vals else None


def _extract_gpu(gpu_tree: dict) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": None,
        "load": None,
        "temp": None,
        "gclk": None,
        "mclk": None,
        "fan": None,
        "power": None,
    }
    if not gpu_tree:
        return out
    name, sections = next(iter(gpu_tree.items()))
    out["name"] = name
    load_sec = sections.get("Load") or {}
    out["load"] = _gpu_overall_load_percent(load_sec)
    temp_sec = sections.get("Temperature") or {}
    out["temp"] = _num(temp_sec.get("GPU Core"))
    clk_sec = sections.get("Clock") or {}
    out["gclk"] = _num(clk_sec.get("GPU Core"))
    out["mclk"] = _num(clk_sec.get("GPU Memory"))
    fan_sec = sections.get("Fan") or {}
    fans = [_num(v) for v in fan_sec.values() if v is not None]
    if fans:
        out["fan"] = max(fans)
    pow_sec = sections.get("Power") or {}
    out["power"] = _num(pow_sec.get("GPU Package"))
    return out


def _extract_storage(storage_tree: dict) -> list[tuple[str, float]]:
    """每个温度传感器一条：(展示用短字符串, 摄氏度)。多块盘、多传感器都会列出。"""
    found: list[tuple[str, float]] = []
    for disk_name, sections in storage_tree.items():
        temp_sec = sections.get("Temperature") or {}
        if not temp_sec:
            continue
        short = disk_name.replace(" SSD", "").replace(" HDD", "").strip()
        if len(short) > 20:
            short = short[:18] + ".."
        multi = len([v for v in temp_sec.values() if _num(v) is not None]) > 1
        for sensor_name, val in temp_sec.items():
            t = _num(val)
            if t is None:
                continue
            sn = sensor_name.replace("Temperature", "T").strip()
            if multi and sn and sn != "T":
                token = f"{short}({sn}):{t:.0f}℃"
            else:
                token = f"{short}:{t:.0f}℃"
            found.append((token, t))
    return found


def _extract_memory_percent(mem_tree: dict) -> float | None:
    for _n, sections in mem_tree.items():
        load_sec = sections.get("Load") or {}
        m = _num(load_sec.get("Memory"))
        if m is not None:
            return m
    return None


def take_snapshot_lhm(comp) -> HardwareSnapshot | None:
    try:
        cpu_tree = comp.cpu
        gpu_tree = comp.gpu
        mem_tree = comp.memory
        storage_tree = comp.storage
    except Exception:
        return None
    try:
        mb_tree = comp.motherboard
    except Exception:
        mb_tree = {}

    cpu_load, cpu_temp, cpu_mhz = _extract_cpu(cpu_tree) if cpu_tree else (None, None, None)
    if cpu_temp is None and mb_tree:
        cpu_temp = _extract_cpu_temp_from_motherboard(mb_tree)
    if cpu_load is None:
        cpu_load = float(psutil.cpu_percent(interval=0.15))

    mem_pct = _extract_memory_percent(mem_tree) if mem_tree else None
    vm = psutil.virtual_memory()
    if mem_pct is None:
        mem_pct = float(vm.percent)

    gpu_i = _extract_gpu(gpu_tree) if gpu_tree else {}

    disk_c = None
    try:
        disk_c = float(psutil.disk_usage("C:\\").percent)
    except OSError:
        pass

    storage_temps = _extract_storage(storage_tree) if storage_tree else []
    storage_temps.sort(key=lambda x: x[1], reverse=True)

    snap = HardwareSnapshot(
        source="lhm",
        cpu_percent=float(cpu_load),
        cpu_temp_c=cpu_temp,
        cpu_clock_mhz=cpu_mhz,
        mem_percent=mem_pct,
        mem_used_gb=vm.used / (1024**3),
        mem_total_gb=vm.total / (1024**3),
        disk_c_percent=disk_c,
        gpu_name=gpu_i.get("name"),
        gpu_load_percent=gpu_i.get("load"),
        gpu_temp_c=gpu_i.get("temp"),
        gpu_clock_mhz=gpu_i.get("gclk"),
        gpu_mem_clock_mhz=gpu_i.get("mclk"),
        gpu_fan_rpm=gpu_i.get("fan"),
        gpu_power_w=gpu_i.get("power"),
        gpu_mem_used_mb=None,
        gpu_mem_total_mb=None,
        storage_temps=storage_temps,
    )
    return _fill_missing_temperatures(snap)


def _psutil_cpu_temp_c() -> float | None:
    try:
        data = psutil.sensors_temperatures()
    except (AttributeError, NotImplementedError):
        return None
    except Exception:
        return None
    vals: list[float] = []
    for _label, entries in data.items():
        for e in entries:
            c = getattr(e, "current", None)
            if c is not None:
                vals.append(float(c))
    return max(vals) if vals else None


def _wmi_cpu_temp_c() -> float | None:
    if os.name != "nt":
        return None
    try:
        import wmi  # type: ignore[import-untyped]
    except ImportError:
        return None
    try:
        w = wmi.WMI(namespace="root\\wmi")
        vals: list[float] = []
        for t in w.MSAcpi_ThermalZoneTemperature():
            vals.append(float(t.CurrentTemperature) / 10.0 - 273.15)
        return max(vals) if vals else None
    except Exception:
        return None


def _nvidia_gpu_temp_c() -> float | None:
    try:
        import pynvml  # type: ignore[import-untyped]
    except ImportError:
        return None
    try:
        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        kind = getattr(pynvml, "NVML_TEMPERATURE_GPU", 0)
        return float(pynvml.nvmlDeviceGetTemperature(h, kind))
    except Exception:
        return None


def _cpu_temp_fallback_chain() -> float | None:
    """Linux 常能 psutil；Windows 可试 OHW WMI，再试 ACPI WMI。"""
    return _psutil_cpu_temp_c() or _ohm_wmi_cpu_temp_c() or _wmi_cpu_temp_c()


def _fill_missing_temperatures(s: HardwareSnapshot) -> HardwareSnapshot:
    """LHM 未给出传感器时，用 NVML / psutil / OHW WMI / ACPI WMI 补 CPU、GPU 温度。"""
    kw: dict[str, Any] = {}
    if s.gpu_temp_c is None:
        gt = _nvidia_gpu_temp_c()
        if gt is not None:
            kw["gpu_temp_c"] = gt
    if s.cpu_temp_c is None:
        ct = _cpu_temp_fallback_chain()
        if ct is not None:
            kw["cpu_temp_c"] = ct
    if not kw:
        return s
    return replace(s, **kw)


def _read_nvidia_metrics_basic() -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": None,
        "load": None,
        "mem_used_mb": None,
        "mem_total_mb": None,
        "gpu_temp_c": None,
    }
    try:
        import pynvml  # type: ignore[import-untyped]
    except ImportError:
        return out
    try:
        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        name = pynvml.nvmlDeviceGetName(h)
        if isinstance(name, bytes):
            name = name.decode(errors="replace")
        out["name"] = name
        out["load"] = float(pynvml.nvmlDeviceGetUtilizationRates(h).gpu)
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
        out["mem_used_mb"] = float(mem.used) / (1024 * 1024)
        out["mem_total_mb"] = float(mem.total) / (1024 * 1024)
        kind = getattr(pynvml, "NVML_TEMPERATURE_GPU", 0)
        out["gpu_temp_c"] = float(pynvml.nvmlDeviceGetTemperature(h, kind))
    except Exception:
        pass
    return out


def take_snapshot_basic() -> HardwareSnapshot:
    cpu = float(psutil.cpu_percent(interval=0.2))
    vm = psutil.virtual_memory()
    disk_c = None
    try:
        disk_c = float(psutil.disk_usage("C:\\").percent)
    except OSError:
        pass
    nv = _read_nvidia_metrics_basic()
    cpu_t = _cpu_temp_fallback_chain()

    snap = HardwareSnapshot(
        source="basic",
        cpu_percent=cpu,
        cpu_temp_c=cpu_t,
        cpu_clock_mhz=None,
        mem_percent=float(vm.percent),
        mem_used_gb=vm.used / (1024**3),
        mem_total_gb=vm.total / (1024**3),
        disk_c_percent=disk_c,
        gpu_name=nv["name"],
        gpu_load_percent=nv["load"],
        gpu_temp_c=nv["gpu_temp_c"],
        gpu_clock_mhz=None,
        gpu_mem_clock_mhz=None,
        gpu_fan_rpm=None,
        gpu_power_w=None,
        gpu_mem_used_mb=nv["mem_used_mb"],
        gpu_mem_total_mb=nv["mem_total_mb"],
        storage_temps=[],
    )
    return _fill_missing_temperatures(snap)


def take_snapshot(*, prefer_lhm: bool = True) -> HardwareSnapshot:
    """采集一帧；Windows 下默认尝试 LHM（需安装 PyLibreHardwareMonitor）。"""
    if prefer_lhm:
        comp = _get_lhm()
        if comp is not None:
            snap = take_snapshot_lhm(comp)
            if snap is not None:
                return snap
    return take_snapshot_basic()


def format_osd_line(
    s: HardwareSnapshot,
    *,
    max_len: int = 200,
    show_c_drive: bool = False,
) -> str:
    """单行紧凑 OSD；默认强调各硬盘温度，不含 C 盘空间占用。"""
    chunks: list[str] = []
    c_cpu = f"CPU {s.cpu_percent:.0f}%"
    if s.cpu_temp_c is not None:
        c_cpu += f" {s.cpu_temp_c:.0f}℃"
    if s.cpu_clock_mhz is not None:
        c_cpu += f" {s.cpu_clock_mhz:.0f}MHz"
    chunks.append(c_cpu)

    chunks.append(f"RAM {s.mem_percent:.0f}%")

    if s.gpu_load_percent is not None or s.gpu_temp_c is not None:
        g = "GPU"
        if s.gpu_load_percent is not None:
            g += f" {s.gpu_load_percent:.0f}%"
        if s.gpu_temp_c is not None:
            g += f" {s.gpu_temp_c:.0f}℃"
        if s.gpu_clock_mhz is not None:
            g += f" {s.gpu_clock_mhz:.0f}MHz"
        if s.gpu_power_w is not None:
            g += f" {s.gpu_power_w:.0f}W"
        chunks.append(g)

    if s.storage_temps:
        chunks.append(" ".join(t[0] for t in s.storage_temps))

    if show_c_drive and s.disk_c_percent is not None:
        chunks.append(f"C: {s.disk_c_percent:.0f}%")

    line = " | ".join(chunks)
    if len(line) > max_len:
        line = line[: max_len - 1] + "…"
    return line


def format_osd_multiline(
    s: HardwareSnapshot,
    *,
    show_c_drive: bool = False,
) -> str:
    """多行文本，便于 dry-run 查看。"""
    lines = [
        f"[{s.source}] CPU  {s.cpu_percent:5.1f}%"
        + (f"  {s.cpu_temp_c:.1f}℃" if s.cpu_temp_c is not None else "")
        + (f"  {s.cpu_clock_mhz:.0f} MHz" if s.cpu_clock_mhz is not None else ""),
        f"       RAM  {s.mem_percent:5.1f}%  ({s.mem_used_gb:.1f}/{s.mem_total_gb:.1f} GB)",
    ]
    if s.gpu_name or s.gpu_load_percent is not None:
        gn = (s.gpu_name or "GPU")[:32]
        line = f"       GPU  {gn}"
        if s.gpu_load_percent is not None:
            line += f"  load {s.gpu_load_percent:.0f}%"
        if s.gpu_temp_c is not None:
            line += f"  {s.gpu_temp_c:.0f}℃"
        if s.gpu_clock_mhz is not None:
            line += f"  core {s.gpu_clock_mhz:.0f} MHz"
        if s.gpu_mem_clock_mhz is not None:
            line += f"  mem {s.gpu_mem_clock_mhz:.0f} MHz"
        if s.gpu_fan_rpm is not None:
            line += f"  fan {s.gpu_fan_rpm:.0f}"
        if s.gpu_power_w is not None:
            line += f"  {s.gpu_power_w:.1f}W"
        lines.append(line)
    if s.storage_temps:
        lines.append("       HDD/SSD 温度:")
        for label, _t in s.storage_temps:
            lines.append(f"         {label}")
    elif s.source == "lhm":
        lines.append("       HDD/SSD 温度: (LHM 未上报，可能无传感器或需管理员运行)")
    if show_c_drive and s.disk_c_percent is not None:
        lines.append(f"       C:   {s.disk_c_percent:.0f}% 已用")
    return "\n".join(lines)


# 兼容旧名称
def take_sample() -> HardwareSnapshot:
    return take_snapshot()


Sample = HardwareSnapshot
