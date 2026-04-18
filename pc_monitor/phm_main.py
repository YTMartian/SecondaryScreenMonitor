"""
使用 PyHardwareMonitor（HardwareMonitor）采集硬件数据，通过串口发送到淘晶驰屏。

依赖：
  pip install HardwareMonitor pythonnet pyserial

建议管理员权限运行。可选安装 PawnIO（见 PyHardwareMonitor 文档）。

示例：
  python -m pc_monitor.phm_main --dry-run --once
  python -m pc_monitor.phm_main --baud 9600
  python -m pc_monitor.phm_main --port COM5 --baud 9600

不写 --port 时自动检测 USB 串口（见 pc_monitor/serial_util.py）。
"""

from __future__ import annotations

import argparse
import sys
import time

import serial

from pc_monitor import tjc
from pc_monitor.serial_util import list_ports_human, resolve_port


def _temp_from_summary(
    summary: dict, key: str, fallback_key: str | None = None
) -> int:
    v = summary.get(key)
    if v is None and fallback_key:
        v = summary.get(fallback_key)
    if v is None:
        return 0
    return max(0, min(100, int(v)))


def _mem_gb_label(summary: dict) -> str:
    u = summary.get("ram_used_gb")
    t = summary.get("ram_total_gb")
    if u is None or t is None:
        return "--G/--G"
    # 两侧统一用 GB；末尾加空格：部分淘晶驰文本控件会裁掉最后一个可见字符
    return f"{float(u):.1f}G/{float(t):.1f}G"


def _fmt_temp_c(summary: dict, key: str) -> str:
    v = summary.get(key)
    if v is None:
        return "--℃"
    return f"{float(v):.0f}℃"


def _fmt_percent(summary: dict, key: str) -> str:
    v = summary.get(key)
    if v is None:
        return "--%"
    return f"{float(v):.0f}%"


def _temp_history_append(
    hist: list[tuple[float, float]],
    now: float,
    val: float | None,
    *,
    window_sec: float,
) -> None:
    """保留 [now-window, now] 内的 (时间戳, 温度) 采样。"""
    cutoff = now - window_sec
    while hist and hist[0][0] < cutoff:
        hist.pop(0)
    if val is not None:
        hist.append((now, float(val)))


def _temp_history_min_max(hist: list[tuple[float, float]]) -> tuple[float | None, float | None]:
    if not hist:
        return None, None
    vals = [t for _, t in hist]
    return min(vals), max(vals)


def _fmt_hour_min_max_lines(tmin: float | None, tmax: float | None) -> str:
    """两行：min:xx℃ / max:xx℃；无数据时为 min:--℃ 与 max:--℃。"""
    if tmin is None or tmax is None:
        return "min:--℃\\rmax:--℃"
    return f"min:{tmin:.0f}℃\\rmax:{tmax:.0f}℃"


def _disk_temp_multiline(summary: dict, *, max_lines: int = 12) -> str:
    """每种硬盘一行：名称: 温度C（无数据时一行提示）。"""
    items: list = summary.get("disk_temps") or []
    if not items:
        return "无硬盘温度"
    lines: list[str] = []
    for name, temp in items[:max_lines]:
        label = str(name).strip()
        lines.append(f"{label}: {float(temp):.0f}℃")
    # 协议换行：发送「\」+「r」两字符，不是单个 CR(0x0D)；与 tjc.text_value 不重复转义 \ 配合
    return "\\r".join(lines)


def build_command_parts(
    text_id: str,
    num_id: str | None,
    cpu_temp_text_id: str | None,
    cpu_load_text_id: str | None,
    gpu_temp_text_id: str | None,
    gpu_load_text_id: str | None,
    cpu_hour_mm_text_id: str | None,
    gpu_hour_mm_text_id: str | None,
    cpu_hour_mm_content: str,
    gpu_hour_mm_content: str,
    mem_bar_id: str | None,
    mem_text_id: str | None,
    disk_text_id: str | None,
    cpu_wave_id: str | None,
    gpu_wave_id: str | None,
    summary: dict,
    *,
    include_text: bool,
    text_line: str = "",
) -> list[bytes]:
    """每条为独立指令（自带 FF FF FF）。先数值/波形，后 OSD 文本，便于屏端逐条解析。"""
    cpu_temp = _temp_from_summary(summary, "cpu_temp_c", "cpu_percent")
    gpu_temp = _temp_from_summary(summary, "gpu_temp_c", "gpu_load_percent")
    ram_pct = _temp_from_summary(summary, "ram_percent")
    parts: list[bytes] = []
    if num_id:
        cpu = summary.get("cpu_percent")
        parts.append(tjc.num_value(num_id, int(cpu) if cpu is not None else 0))
    if cpu_temp_text_id:
        parts.append(
            tjc.text_value(cpu_temp_text_id, _fmt_temp_c(summary, "cpu_temp_c"))
        )
    if cpu_load_text_id:
        parts.append(
            tjc.text_value(cpu_load_text_id, _fmt_percent(summary, "cpu_percent"))
        )
    if gpu_temp_text_id:
        parts.append(
            tjc.text_value(gpu_temp_text_id, _fmt_temp_c(summary, "gpu_temp_c"))
        )
    if gpu_load_text_id:
        parts.append(
            tjc.text_value(
                gpu_load_text_id, _fmt_percent(summary, "gpu_load_percent")
            )
        )
    if cpu_hour_mm_text_id:
        parts.append(tjc.text_value(cpu_hour_mm_text_id, cpu_hour_mm_content))
    if gpu_hour_mm_text_id:
        parts.append(tjc.text_value(gpu_hour_mm_text_id, gpu_hour_mm_content))
    if mem_bar_id:
        parts.append(tjc.num_value(mem_bar_id, ram_pct))
    if mem_text_id:
        parts.append(tjc.text_value(mem_text_id, _mem_gb_label(summary)))
    if disk_text_id:
        parts.append(tjc.text_value(disk_text_id, _disk_temp_multiline(summary)))
    if cpu_wave_id:
        parts.append(tjc.wave_add(cpu_wave_id, 0, cpu_temp))
    if gpu_wave_id:
        parts.append(tjc.wave_add(gpu_wave_id, 0, gpu_temp))
    if include_text:
        parts.append(tjc.text_value(text_id, text_line))
    return parts


def write_tjc_parts(
    ser: serial.Serial,
    parts: list[bytes],
    *,
    inter_delay: float,
) -> None:
    for p in parts:
        ser.write(p)
        ser.flush()
        if inter_delay > 0:
            time.sleep(inter_delay)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="PyHardwareMonitor 采集 → 串口发往淘晶驰 USART HMI 屏"
    )
    p.add_argument(
        "--port",
        default="auto",
        help="串口，如 COM5；省略或 auto 则自动检测（多口时优先 CH340/CP2102 等 USB 串口）",
    )
    p.add_argument("--baud", type=int, default=9600, help="波特率，与屏工程一致")
    p.add_argument("--interval", type=float, default=1.0, help="主循环刷新间隔（秒），CPU/GPU/内存等")
    p.add_argument("--page", default="page0", help="页面名")
    p.add_argument("--text-id", default="t0", dest="text_id", help="文本控件 id")
    p.add_argument(
        "--num-id",
        default="",
        dest="num_id",
        help="额外数字控件 id（空则不发；一般不用）",
    )
    p.add_argument(
        "--cpu-temp-text-id",
        default="t1",
        dest="cpu_temp_text_id",
        help="CPU 温度文本（℃）",
    )
    p.add_argument(
        "--cpu-load-text-id",
        default="t4",
        dest="cpu_load_text_id",
        help="CPU 占用文本（%%）",
    )
    p.add_argument(
        "--gpu-temp-text-id",
        default="t3",
        dest="gpu_temp_text_id",
        help="GPU 温度文本（℃）",
    )
    p.add_argument(
        "--gpu-load-text-id",
        default="t5",
        dest="gpu_load_text_id",
        help="GPU 占用文本（%%）",
    )
    p.add_argument(
        "--cpu-hour-mm-text-id",
        default="t10",
        dest="cpu_hour_mm_text_id",
        help="近 1 小时 CPU 温度 min/max 两行文本",
    )
    p.add_argument(
        "--gpu-hour-mm-text-id",
        default="t9",
        dest="gpu_hour_mm_text_id",
        help="近 1 小时 GPU 温度 min/max 两行文本",
    )
    p.add_argument(
        "--hour-temp-window-sec",
        type=float,
        default=3600.0,
        dest="hour_temp_window_sec",
        help="统计 CPU/GPU 温度最大最小的滑动窗口（秒），默认 3600=1 小时",
    )
    p.add_argument("--cpu-wave-id", default="s0", dest="cpu_wave_id", help="CPU 温度波形控件 id")
    p.add_argument("--gpu-wave-id", default="s1", dest="gpu_wave_id", help="GPU 温度波形控件 id")
    p.add_argument(
        "--mem-bar-id",
        default="j0",
        dest="mem_bar_id",
        help="内存占用进度条 id（淘晶驰用 val 表示 0~100）",
    )
    p.add_argument(
        "--mem-text-id",
        default="t6",
        dest="mem_text_id",
        help="内存占用文本 id，格式 xx.xG/yy.yG",
    )
    p.add_argument(
        "--disk-text-id",
        default="t8",
        dest="disk_text_id",
        help="硬盘温度多行文本 id，每盘一行",
    )
    p.add_argument(
        "--disk-interval",
        type=float,
        default=10.0,
        dest="disk_interval",
        help="硬盘温度 t8 刷新间隔（秒），可大于 --interval，默认 10",
    )
    p.add_argument(
        "--max-len",
        type=int,
        default=300,
        dest="max_len",
        help="单行 OSD 最大字符数",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="不打开串口，只打印 OSD 与字节数",
    )
    p.add_argument(
        "--once",
        action="store_true",
        help="只发送一轮后退出",
    )
    p.add_argument(
        "--quiet",
        action="store_true",
        help="不打印 OSD 文本（仅串口写）",
    )
    p.add_argument(
        "--list-ports",
        action="store_true",
        help="列出当前串口后退出",
    )
    p.add_argument(
        "--send-osd-text",
        action="store_true",
        dest="send_osd_text",
        help="发送整行 OSD 到文本控件（默认关闭，避免覆盖固定标题如 t0='CPU'）",
    )
    p.add_argument(
        "--no-initial-page",
        action="store_true",
        dest="no_initial_page",
        help="启动时不发送 page 指令（屏已在目标页时用）",
    )
    p.add_argument(
        "--inter-command-delay",
        type=float,
        default=0.02,
        dest="inter_command_delay",
        help="多条指令之间的间隔秒数（分条发送，默认 0.02）",
    )
    p.add_argument(
        "--uart-test",
        default="",
        dest="uart_test",
        help='仅测串口：不启动硬件采集。例 "67" 或 "67,52"（CPU,GPU 测试值）',
    )
    args = p.parse_args(argv)

    if args.list_ports:
        for dev, desc in list_ports_human():
            print(f"{dev}\t{desc}")
        return 0

    def _parse_uart_pair(s: str) -> tuple[int, int]:
        s = s.strip()
        if "," in s:
            a, b = s.split(",", 1)
            return int(a.strip()), int(b.strip())
        v = int(s)
        return v, v

    # 纯串口自检：不依赖 HardwareMonitor，快速验证 COM/波特率/控件名
    if args.uart_test.strip():
        cpu_v, gpu_v = _parse_uart_pair(args.uart_test)
        cpu_v = max(0, min(100, cpu_v))
        gpu_v = max(0, min(100, gpu_v))
        if args.dry_run:
            parts = [
                tjc.text_value(args.cpu_temp_text_id, f"{cpu_v}℃"),
                tjc.text_value(args.cpu_load_text_id, f"{cpu_v}%"),
                tjc.text_value(args.gpu_temp_text_id, f"{gpu_v}℃"),
                tjc.text_value(args.gpu_load_text_id, f"{gpu_v}%"),
                tjc.text_value(
                    args.cpu_hour_mm_text_id,
                    f"min:{cpu_v}℃\\rmax:{cpu_v + 5}℃",
                ),
                tjc.text_value(
                    args.gpu_hour_mm_text_id,
                    f"min:{gpu_v}℃\\rmax:{gpu_v + 4}℃",
                ),
                tjc.num_value(args.mem_bar_id, 55),
                tjc.text_value(args.mem_text_id, "10.5G/32.0G"),
                tjc.text_value(args.disk_text_id, "NVMe: 38℃\\rSSD: 42℃"),
                tjc.wave_add(args.cpu_wave_id, 0, cpu_v),
                tjc.wave_add(args.gpu_wave_id, 0, gpu_v),
            ]
            if args.send_osd_text:
                parts.append(
                    tjc.text_value(
                        args.text_id, f"UART TEST CPU{cpu_v} GPU{gpu_v}"
                    )
                )
            n = sum(len(p) for p in parts)
            print(
                f"[dry-run] uart-test: {len(parts)} commands, {n} bytes total",
                flush=True,
            )
            return 0
        dev, resolved = resolve_port(args.port)
        if dev is None:
            print(resolved, file=sys.stderr)
            return 2
        print(resolved, flush=True)
        ser = serial.Serial(dev, args.baud, timeout=1)
        try:
            ser.dtr = False
            ser.rts = False
        except Exception:
            pass
        try:
            if not args.no_initial_page:
                ser.write(tjc.page(args.page))
                ser.flush()
                time.sleep(0.08)
            parts = [
                tjc.text_value(args.cpu_temp_text_id, f"{cpu_v}℃"),
                tjc.text_value(args.cpu_load_text_id, f"{cpu_v}%"),
                tjc.text_value(args.gpu_temp_text_id, f"{gpu_v}℃"),
                tjc.text_value(args.gpu_load_text_id, f"{gpu_v}%"),
                tjc.text_value(
                    args.cpu_hour_mm_text_id,
                    f"min:{cpu_v}℃\\rmax:{cpu_v + 5}℃",
                ),
                tjc.text_value(
                    args.gpu_hour_mm_text_id,
                    f"min:{gpu_v}℃\\rmax:{gpu_v + 4}℃",
                ),
                tjc.num_value(args.mem_bar_id, 55),
                tjc.text_value(args.mem_text_id, "10.5G/32.0G"),
                tjc.text_value(args.disk_text_id, "NVMe: 38℃\\rSSD: 42℃"),
                tjc.wave_add(args.cpu_wave_id, 0, cpu_v),
                tjc.wave_add(args.gpu_wave_id, 0, gpu_v),
            ]
            if args.send_osd_text:
                parts.append(
                    tjc.text_value(
                        args.text_id, f"UART TEST CPU{cpu_v} GPU{gpu_v}"
                    )
                )
            write_tjc_parts(
                ser,
                parts,
                inter_delay=args.inter_command_delay,
            )
            print("uart-test: done.", flush=True)
        finally:
            ser.close()
        return 0

    from pc_monitor.phm_hw import (
        collect_rows,
        format_osd_line,
        open_computer,
        summarize_for_osd,
    )

    ser = None
    num_id = args.num_id.strip() or None
    cpu_temp_text_id = args.cpu_temp_text_id.strip() or None
    cpu_load_text_id = args.cpu_load_text_id.strip() or None
    gpu_temp_text_id = args.gpu_temp_text_id.strip() or None
    gpu_load_text_id = args.gpu_load_text_id.strip() or None
    cpu_hour_mm_text_id = args.cpu_hour_mm_text_id.strip() or None
    gpu_hour_mm_text_id = args.gpu_hour_mm_text_id.strip() or None
    mem_bar_id = args.mem_bar_id.strip() or None
    mem_text_id = args.mem_text_id.strip() or None
    disk_text_id = args.disk_text_id.strip() or None
    cpu_wave_id = args.cpu_wave_id.strip() or None
    gpu_wave_id = args.gpu_wave_id.strip() or None
    computer = None

    try:
        computer = open_computer(all=True)
        if not args.quiet:
            print("PyHardwareMonitor 已就绪（建议管理员权限）。Ctrl+C 结束。\n", flush=True)

        # 串口在采集就绪后再打开：避免长时间占用 COM，且与串口助手测试时的打开顺序更接近。
        if not args.dry_run:
            dev, resolved = resolve_port(args.port)
            if dev is None:
                print(resolved, file=sys.stderr)
                return 2
            if not args.quiet:
                print(resolved, flush=True)
            ser = serial.Serial(dev, args.baud, timeout=1)
            # Windows/CH340 等打开串口时可能拉 DTR/RTS，部分模块会复位或进入异常状态。
            try:
                ser.dtr = False
                ser.rts = False
            except Exception:
                pass
            # 只在启动时切一次页面，避免循环切页导致后续控件更新被吞掉。
            if not args.no_initial_page:
                ser.write(tjc.page(args.page))
                ser.flush()
                time.sleep(0.08)
            if not args.quiet:
                print("串口已打开，开始发送。\n", flush=True)

        next_disk_at = 0.0
        cpu_temp_hist: list[tuple[float, float]] = []
        gpu_temp_hist: list[tuple[float, float]] = []
        hour_win = max(60.0, float(args.hour_temp_window_sec))
        while True:
            rows = collect_rows(computer)
            summary = summarize_for_osd(rows)
            line = format_osd_line(summary, max_len=args.max_len)
            now = time.monotonic()
            _temp_history_append(
                cpu_temp_hist,
                now,
                summary.get("cpu_temp_c"),
                window_sec=hour_win,
            )
            _temp_history_append(
                gpu_temp_hist,
                now,
                summary.get("gpu_temp_c"),
                window_sec=hour_win,
            )
            lo_cpu, hi_cpu = _temp_history_min_max(cpu_temp_hist)
            lo_gpu, hi_gpu = _temp_history_min_max(gpu_temp_hist)
            cpu_hour_mm_body = _fmt_hour_min_max_lines(lo_cpu, hi_cpu)
            gpu_hour_mm_body = _fmt_hour_min_max_lines(lo_gpu, hi_gpu)
            # 硬盘温度单独降频：其余控件每 --interval 更新，t8 每 --disk-interval 更新
            send_disk = bool(disk_text_id) and (
                now >= next_disk_at or args.once
            )
            effective_disk_id = disk_text_id if send_disk else None
            if send_disk and disk_text_id:
                next_disk_at = now + max(0.1, float(args.disk_interval))

            parts = build_command_parts(
                args.text_id,
                num_id,
                cpu_temp_text_id,
                cpu_load_text_id,
                gpu_temp_text_id,
                gpu_load_text_id,
                cpu_hour_mm_text_id,
                gpu_hour_mm_text_id,
                cpu_hour_mm_body,
                gpu_hour_mm_body,
                mem_bar_id,
                mem_text_id,
                effective_disk_id,
                cpu_wave_id,
                gpu_wave_id,
                summary,
                include_text=args.send_osd_text,
                text_line=line,
            )
            total_b = sum(len(p) for p in parts)

            if not args.quiet:
                print(line, flush=True)
                print(
                    f"  [串口] {len(parts)} 条指令，共 {total_b} 字节 → page={args.page}",
                    flush=True,
                )

            if args.dry_run:
                pass
            else:
                assert ser is not None
                try:
                    write_tjc_parts(
                        ser,
                        parts,
                        inter_delay=args.inter_command_delay,
                    )
                except serial.SerialException as e:
                    print(f"串口写入失败: {e}", file=sys.stderr)
                    raise

            if args.once:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        if ser is not None and ser.is_open:
            ser.close()
        if computer is not None:
            try:
                computer.Close()
            except Exception:
                pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
