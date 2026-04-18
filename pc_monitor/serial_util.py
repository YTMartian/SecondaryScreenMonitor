"""串口列举与自动选择（便于打包成 exe 后免手填 COM 号）。"""

from __future__ import annotations

from serial.tools import list_ports

# USB 转串口常见关键词（CH340 / CP2102 / FTDI 等）
_USB_SERIAL_HINTS = (
    "CH340",
    "CH341",
    "CP210",
    "Silicon Labs",
    "FTDI",
    "USB Serial",
    "USB-SERIAL",
    "wch.cn",
    "UART",
    "Seriell",  # 部分德语系统描述
)


def list_ports_human() -> list[tuple[str, str]]:
    """[(COMx, 描述), ...]"""
    out: list[tuple[str, str]] = []
    for p in list_ports.comports():
        desc = p.description or ""
        if p.manufacturer:
            desc = f"{desc} ({p.manufacturer})".strip()
        out.append((p.device, desc or p.device))
    return out


def autodetect_serial_port() -> str | None:
    """
    自动选一个串口：无则 None；仅一个则用之；多个时优先匹配 USB 转串口常见描述，
    否则用列表中的第一个。
    """
    ports = list(list_ports.comports())
    if not ports:
        return None
    if len(ports) == 1:
        return ports[0].device

    scored: list[tuple[int, str, str]] = []
    for p in ports:
        blob = f"{p.description or ''} {p.manufacturer or ''} {p.hwid or ''}"
        score = 0
        low = blob.lower()
        for hint in _USB_SERIAL_HINTS:
            if hint.lower() in low:
                score += 12
        if p.vid is not None and p.pid is not None:
            score += 4
        if "VID" in (p.hwid or "").upper():
            score += 2
        scored.append((score, p.device, blob[:120]))

    scored.sort(key=lambda x: -x[0])
    if scored[0][0] > 0:
        return scored[0][1]
    return ports[0].device


def resolve_port(port: str) -> tuple[str | None, str]:
    """
    port 为 ''、'auto'、'AUTO' 时自动检测。
    返回 (设备名, 说明文字)；失败时 (None, 错误说明)。
    """
    p = (port or "").strip()
    if p.lower() in ("", "auto"):
        dev = autodetect_serial_port()
        if dev is None:
            return None, "未找到任何串口，请插入 USB 转 TTL 或检查驱动。"
        return dev, f"自动选择串口: {dev}"
    return p, f"使用指定串口: {p}"
