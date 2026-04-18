"""
电脑资源监控 → 串口发送（淘晶驰协议占位控件名可在命令行修改）。

示例：
  python -m pc_monitor.main --dry-run --once
  python -m pc_monitor.main --port COM5 --baud 9600
"""

from __future__ import annotations

import argparse
import sys
import time

import serial

from pc_monitor import tjc
from pc_monitor.metrics import (
    HardwareSnapshot,
    format_osd_line,
    format_osd_multiline,
    take_snapshot,
    take_snapshot_basic,
)
from pc_monitor.serial_util import list_ports_human, resolve_port


def build_payload(
    page_name: str,
    text_id: str,
    num_id: str | None,
    s: HardwareSnapshot,
    *,
    max_len: int,
    show_c_drive: bool,
) -> bytes:
    parts: list[bytes] = [tjc.page(page_name)]
    line = format_osd_line(s, max_len=max_len, show_c_drive=show_c_drive)
    parts.append(tjc.text_value(text_id, line))
    if num_id:
        parts.append(tjc.num_value(num_id, int(s.cpu_percent)))
    return b"".join(parts)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="PC 监控并通过串口发往淘晶驰屏（默认同 MSI OSD：温度/频率/硬盘等，依赖 PyLibreHardwareMonitor）"
    )
    p.add_argument(
        "--port",
        default="auto",
        help="串口，如 COM5；默认 auto 自动检测",
    )
    p.add_argument("--baud", type=int, default=9600, help="波特率，需与屏工程一致")
    p.add_argument("--interval", type=float, default=1.0, help="采样间隔（秒）")
    p.add_argument("--page", default="page0", help="USART HMI 页面名")
    p.add_argument("--text-id", default="t0", dest="text_id", help="文本控件 id")
    p.add_argument(
        "--num-id",
        default="",
        dest="num_id",
        help="数字控件 id（空则只发文本）",
    )
    p.add_argument(
        "--max-len",
        type=int,
        default=200,
        dest="max_len",
        help="单行 OSD 最大字符数（串口屏过长可减小）",
    )
    p.add_argument(
        "--basic",
        action="store_true",
        help="强制使用 psutil/NVIDIA 简易采集（无温度/频率/硬盘温度）",
    )
    p.add_argument(
        "--show-c-drive",
        action="store_true",
        dest="show_c_drive",
        help="在 OSD 中额外显示 C 盘空间占用（默认不显示，仅展示各硬盘温度）",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="不打开串口，只打印采集值与待发字节长度",
    )
    p.add_argument(
        "--once",
        action="store_true",
        help="只运行一轮后退出（便于自检）",
    )
    p.add_argument(
        "--list-ports",
        action="store_true",
        help="列出串口后退出",
    )
    args = p.parse_args(argv)

    if args.list_ports:
        for dev, desc in list_ports_human():
            print(f"{dev}\t{desc}")
        return 0

    ser = None
    resolved = ""
    if not args.dry_run:
        dev, resolved = resolve_port(args.port)
        if dev is None:
            print(resolved, file=sys.stderr)
            return 2
        print(resolved, flush=True)
        ser = serial.Serial(dev, args.baud, timeout=1)

    num_id = args.num_id.strip() or None

    try:
        while True:
            if args.basic:
                sample = take_snapshot_basic()
            else:
                sample = take_snapshot(prefer_lhm=True)
            payload = build_payload(
                args.page,
                args.text_id,
                num_id,
                sample,
                max_len=args.max_len,
                show_c_drive=args.show_c_drive,
            )
            if args.dry_run:
                print(format_osd_multiline(sample, show_c_drive=args.show_c_drive))
                print(
                    f"[dry-run] osd_line={format_osd_line(sample, max_len=args.max_len, show_c_drive=args.show_c_drive)!r}"
                )
                print(f"[dry-run] payload_bytes={len(payload)}")
            else:
                assert ser is not None
                ser.write(payload)
                ser.flush()
            if args.once:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        if ser is not None and ser.is_open:
            ser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
