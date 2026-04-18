### 功能

外置副屏，通过USB连接电脑，可以显示CPU、内存、显卡、硬盘等监控信息，详细功能包括：
- 炫酷的UI效果
- 显示CPU占用、温度
- 显示内存占用、频率、温度等
- 显示显卡占用、频率、温度等
- 显示硬盘温度等
- 电脑端的监控程序
- 副屏低功耗，通过电脑USB连接供电和数据传输

### 已有材料

| 名称 | 规格 / 备注 | 参考费用 |
|------|-------------|----------|
| 淘晶驰串口屏 | T1 系列，2.8 寸，电阻触摸 | ￥30 + ￥8 快递 |
| USB 转 TTL 模块 | CH340 | ￥4.64 |
| Arduino UNO 开发板 | ATmega328P UNO-R3（本方案不使用） | — |

### 电脑端程序运行

### ui设计

- 主页：即默认的监控页面，显示各种监控信息
- 右上角设置
- 亮度：调整亮度
- 背景：设置监控的背景图
- 刷新：监控刷新频率
- 存储：查看存储占用

#### 环境

```bash
pip install -r requirements.txt
```

可选：按 [PyHardwareMonitor](https://github.com/snip3rnick/PyHardwareMonitor) 说明安装 **PawnIO**（如 `winget install PawnIO`），主板传感器更全。建议 **管理员身份** 运行监控程序。

#### 串口：默认可自动检测

**不必每次手写 COM 号。** `phm_main` 默认 `--port auto`：枚举本机串口，若只有一个则用之；若有多个则优先匹配 **CH340 / CP2102 / FTDI** 等 USB 转串口常见描述。仍可直接指定：`--port COM5`。

#### 波特率（T1 串口屏重点）

- **已验证可成功运行的主命令：`python -m pc_monitor.phm_main --page page1 --baud 9600`**
- 本项目实际联调中，**T1 串口屏有效波特率为 `9600`**。
- 若你在串口助手里手工发 `n0.val=67` 能生效，但 Python 无反应，首查波特率是否一致。
- 建议把屏工程和 Python 命令都统一到 `9600`，避免一端改了另一端忘记同步。
- 本仓库后续示例默认都使用 `--baud 9600`。

可用最小脚本扫描常见波特率（会依次尝试 `9600/19200/38400/57600/115200/230400`）：

```bash
python examples/send_n0_test.py --port COM4 --page page1 --value 66 --scan-baud
```

看到哪一档有反应，就把主程序固定到该波特率；对 T1 通常就是 `9600`。

查看当前串口列表：

```bash
python -m pc_monitor.phm_main --list-ports
```

#### 运行示例

```bash
# 已验证可成功运行（T1 + page1）：
python -m pc_monitor.phm_main --page page1 --baud 9600

# 只打印、不写串口（自检）
python -m pc_monitor.phm_main --dry-run --once

# 持续发送（自动选串口）
python -m pc_monitor.phm_main --page page1 --baud 9600

# 指定串口
python -m pc_monitor.phm_main --page page1 --port COM5 --baud 9600
```

常用参数：

| 参数 | 说明 |
|------|------|
| `--port COMx` / `auto` | 串口；**默认 auto 自动检测** |
| `--list-ports` | 列出串口后退出 |
| `--baud 9600` | 波特率，与屏工程一致（**T1 建议/实测 9600**） |
| `--page page0` | USART HMI 页面名 |
| `--text-id t0` | 文本控件 id，用于显示整行 OSD |
| `--interval 1.0` | 刷新间隔（秒） |
| `--max-len 300` | 单行最大字符数，过长会截断 |
| `--once` | 只发送一轮后退出 |
| `--quiet` | 不打印 OSD，仅写串口 |
| `--dry-run` | 不打开串口，只打印 |

也可运行 `python examples/phm_monitor_demo.py`（会自动把项目根加入路径），效果与 `phm_main` 相同。

#### 用 PyInstaller 打包

打包后同样支持 **自动串口**。在项目根目录执行（按实际调整）：

```bash
pyinstaller -F -n SecondaryScreenMonitor --paths . --hidden-import serial.tools.list_ports pc_monitor/phm_main.py
```

若提示缺模块，再补 `--hidden-import` 或 `--collect-all serial`。生成目录里运行 `SecondaryScreenMonitor.exe` 即可；可在快捷方式中附加 `--quiet` 等参数。机器上**同时插多个 USB 串口**时，自动选择可能不是 CH340，请用 `--port COMx` 固定。

> 提示：如果 exe 运行后屏无反应，请优先确认你仍在用 `9600`，并且屏工程串口波特率与之一致。

#### 备选：PyLibreHardwareMonitor 采集

不装 `HardwareMonitor` 时可用另一套采集（`pc_monitor/metrics.py`）：

```bash
python -m pc_monitor.main --dry-run --once
python -m pc_monitor.main --baud 9600
python -m pc_monitor.main --port COM5 --baud 9600
```

详见 `pc_monitor/main.py` 中的 `--basic`、`--show-c-drive` 等说明。

