"""最小串口测试：发送 page + n0.val，支持重复发送与延时。"""

from __future__ import annotations

import argparse
import time

import serial


TERMINATOR = bytes((0xFF, 0xFF, 0xFF))


def main() -> int:
    p = argparse.ArgumentParser(description="Send page + n0.val test commands")
    p.add_argument("--port", default="COM4", help="串口号，如 COM4")
    p.add_argument("--baud", type=int, default=9600, help="波特率")
    p.add_argument("--page", default="page1", help="页面名；空字符串表示不切页")
    p.add_argument("--value", type=int, default=66, help="要发送的 n0 数值")
    p.add_argument("--repeat", type=int, default=10, help="重复发送 n0 命令次数")
    p.add_argument("--interval", type=float, default=0.2, help="两次发送间隔秒")
    p.add_argument("--open-delay", type=float, default=0.5, help="打开串口后的等待秒")
    p.add_argument(
        "--scan-baud",
        action="store_true",
        dest="scan_baud",
        help="扫描常见波特率并逐个发送（用于排查波特率不一致）",
    )
    args = p.parse_args()

    n0_cmd = f"n0.val={int(args.value)}".encode("ascii") + TERMINATOR
    page_cmd = None
    if args.page.strip():
        page_cmd = f"page {args.page.strip()}".encode("ascii") + TERMINATOR

    print(f"target port: {args.port}")
    if page_cmd:
        print(f"page cmd bytes: {page_cmd!r}")
    print(f"n0 cmd bytes: {n0_cmd!r}")

    baud_list = [args.baud]
    if args.scan_baud:
        baud_list = [9600, 19200, 38400, 57600, 9600, 230400]

    for baud in baud_list:
        print(f"\nopen -> {args.port} @ {baud}")
        ser = serial.Serial(args.port, baud, timeout=1)
        try:
            time.sleep(max(0.0, args.open_delay))
            if page_cmd:
                ser.write(page_cmd)
                ser.flush()
                time.sleep(0.1)
            for i in range(max(1, args.repeat)):
                ser.write(n0_cmd)
                ser.flush()
                print(f"sent n0 #{i+1} @ {baud}")
                time.sleep(max(0.0, args.interval))
        finally:
            ser.close()

    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
