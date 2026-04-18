"""
PyHardwareMonitor（PyPI: HardwareMonitor）采集与 OSD 格式化。
需：pip install HardwareMonitor pythonnet；建议管理员运行。
"""

from __future__ import annotations

import sys
from typing import Any

try:
    from HardwareMonitor.Util import OpenComputer, SensorValueToString
except ImportError as e:
    OpenComputer = None  # type: ignore[assignment,misc]
    SensorValueToString = None  # type: ignore[assignment,misc]
    _IMPORT_ERR = e
else:
    _IMPORT_ERR = None


def ensure_hardware_monitor() -> None:
    if OpenComputer is None:
        print(
            "无法导入 HardwareMonitor。请安装：\n"
            "  pip install HardwareMonitor pythonnet\n"
            f"详情: {_IMPORT_ERR}",
            file=sys.stderr,
        )
        raise SystemExit(1) from _IMPORT_ERR


def open_computer(**kwargs: Any):
    ensure_hardware_monitor()
    return OpenComputer(**kwargs)


def _walk_sensors(root_hw, hw, path: tuple[str, ...] = ()) -> Any:
    p = path + (hw.Name,)
    root_kind = str(root_hw.HardwareType)
    for sensor in hw.Sensors:
        yield root_kind, p, sensor
    for sub in hw.SubHardware:
        yield from _walk_sensors(root_hw, sub, p)


def collect_rows(computer) -> list[dict[str, Any]]:
    ensure_hardware_monitor()
    computer.Update()
    rows: list[dict[str, Any]] = []
    for root in computer.Hardware:
        for root_kind, path, sensor in _walk_sensors(root, root):
            try:
                val = sensor.Value
                if val is None:
                    continue
                st = sensor.SensorType
                rows.append(
                    {
                        "root_kind": root_kind,
                        "path": " / ".join(path),
                        "sensor_name": sensor.Name or "",
                        "sensor_kind": str(st),
                        "value": float(val),
                        "display": SensorValueToString(float(val), st),
                    }
                )
            except Exception:
                continue
    return rows


def _is_cpu_temperature_row(r: dict[str, Any]) -> bool:
    """
    判断是否为 CPU 相关温度（°C）。
    不少主板把 CPU / PECI 温度放在 Motherboard、EmbeddedController 下，而非 Cpu 节点。
    """
    sk = r["sensor_kind"]
    if "Temperature" not in sk:
        return False
    name = r["sensor_name"].lower()
    path_l = r["path"].lower()
    root = r["root_kind"].lower()
    # 非实际温度（距离、归一化量）
    if "distance" in name and "tjmax" in name:
        return False
    if "gpu" in root or "graphics" in root:
        return False
    if "storage" in root or any(x in path_l for x in ("/ssd", "/nvme", "/hdd", "storage")):
        return False
    if root == "cpu" or root.endswith("cpu") or "cpu" in root.replace("hardwaretype.", ""):
        return True
    if "cpu" in path_l and "gpu" not in path_l:
        return True
    if any(
        x in name
        for x in (
            "cpu package",
            "cpu core",
            "package",
            "core max",
            "core average",
            "tctl",
            "tdie",
            "ccd",
        )
    ):
        return True
    if "core #" in name or name.startswith("core "):
        if "gpu" not in path_l and "memory" not in name:
            return True
    if "motherboard" in root or "embedded" in root or "superio" in root:
        if any(x in name for x in ("cpu", "peci", "tdie", "tctl", "socket", "proximity")):
            if "pch" in name or "chipset" in name:
                return False
            return True
    return False


def summarize_for_osd(rows: list[dict[str, Any]]) -> dict[str, Any]:
    cpu_load = cpu_temp = cpu_clock = None
    ram_load = None
    gpu_load = gpu_temp = gpu_core_mhz = gpu_mem_mhz = None
    disk_temps: list[tuple[str, float]] = []

    for r in rows:
        name = r["sensor_name"].lower()
        sk = r["sensor_kind"]
        v = r["value"]
        path_l = r["path"].lower()
        root = r["root_kind"].lower()

        if "Temperature" in sk:
            if "gpu" in root:
                if "memory" in name and "junction" in name:
                    pass
                elif gpu_temp is None or "core" in name:
                    gpu_temp = v
            elif _is_cpu_temperature_row(r):
                cpu_temp = v if cpu_temp is None else max(cpu_temp, v)
            elif any(x in path_l for x in ("ssd", "nvme", "hdd", "storage")):
                # 使用路径末段作为盘名，不截断（串口屏 t8 多行可显示完整型号）
                short = (r["path"].split(" / ")[-1] or "").strip() or (
                    r.get("sensor_name") or ""
                ).strip()
                disk_temps.append((short, v))

        if "Load" in sk:
            if "cpu total" in name:
                cpu_load = v
            elif "memory" in name and "virtual" not in name and "cpu" not in name:
                if ram_load is None or "memory" == name.strip():
                    ram_load = v
            elif "gpu" in root and "core" in name and "memory" not in name:
                gpu_load = v

        if "Clock" in sk:
            if "gpu" in root and "core" in name:
                gpu_core_mhz = v
            if "gpu" in root and "memory" in name:
                gpu_mem_mhz = v
            if "cpu" in root and "core" in name and cpu_clock is None:
                cpu_clock = v

    ram_used_gb: float | None = None
    ram_total_gb: float | None = None
    try:
        import psutil

        vm = psutil.virtual_memory()
        ram_used_gb = float(vm.used / (1024**3))
        ram_total_gb = float(vm.total / (1024**3))
        if ram_load is None and ram_total_gb and ram_total_gb > 0:
            ram_load = float(100.0 * ram_used_gb / ram_total_gb)
    except Exception:
        pass

    return {
        "cpu_percent": cpu_load,
        "cpu_temp_c": cpu_temp,
        "cpu_clock_mhz": cpu_clock,
        "ram_percent": ram_load,
        "ram_used_gb": ram_used_gb,
        "ram_total_gb": ram_total_gb,
        "gpu_load_percent": gpu_load,
        "gpu_temp_c": gpu_temp,
        "gpu_core_mhz": gpu_core_mhz,
        "gpu_mem_mhz": gpu_mem_mhz,
        "disk_temps": disk_temps,
    }


def format_osd_line(summary: dict[str, Any], *, max_len: int = 300) -> str:
    parts: list[str] = []
    if summary.get("cpu_percent") is not None:
        s = f"CPU {summary['cpu_percent']:.0f}%"
        if summary.get("cpu_temp_c") is not None:
            s += f" {summary['cpu_temp_c']:.0f}℃"
        if summary.get("cpu_clock_mhz") is not None:
            s += f" {summary['cpu_clock_mhz']:.0f}MHz"
        parts.append(s)
    if summary.get("ram_percent") is not None:
        parts.append(f"RAM {summary['ram_percent']:.0f}%")
    g_parts: list[str] = []
    if summary.get("gpu_load_percent") is not None:
        g_parts.append(f"{summary['gpu_load_percent']:.0f}%")
    if summary.get("gpu_temp_c") is not None:
        g_parts.append(f"{summary['gpu_temp_c']:.0f}℃")
    if summary.get("gpu_core_mhz") is not None:
        g_parts.append(f"{summary['gpu_core_mhz']:.0f}MHz")
    if g_parts:
        parts.append("GPU " + " ".join(g_parts))
    if summary.get("disk_temps"):
        parts.append(
            " ".join(f"{n}:{t:.0f}℃" for n, t in summary["disk_temps"][:8])
        )
    line = " | ".join(parts)
    if len(line) > max_len:
        line = line[: max_len - 1] + "…"
    return line
