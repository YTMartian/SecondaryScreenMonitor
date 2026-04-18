"""淘晶驰类串口屏：指令以三个 0xFF 结尾（与常见 USART HMI 一致）。"""

from __future__ import annotations

TERMINATOR = bytes((0xFF, 0xFF, 0xFF))

# 淘晶驰 T1 等常用 GB2312/GBK 点阵字库；整条指令需按字库编码发送，勿用 UTF-8，否则中文/℃ 会乱码。
_DEFAULT_TX_ENCODING = "gbk"


def encode_command(text: str, encoding: str = _DEFAULT_TX_ENCODING) -> bytes:
    return text.encode(encoding, errors="replace") + TERMINATOR


def page(name: str) -> bytes:
    return encode_command(f"page {name}")


def text_value(component_id: str, content: str) -> bytes:
    # 淘晶驰/类 Nextion：换行要用协议里的「反斜杠+r」两字符 \r，不能把每个 \ 都加倍，
    # 否则 \r 会变成 \\r，屏端无法换行。仅转义双引号即可。
    escaped = content.replace('"', '\\"')
    return encode_command(f'{component_id}.txt="{escaped}"')


def num_value(component_id: str, value: int) -> bytes:
    return encode_command(f"{component_id}.val={int(value)}")


def wave_add(component_id: str, channel: int, value: int) -> bytes:
    v = max(0, min(255, int(value)))
    return encode_command(f"add {component_id}.id,{int(channel)},{v}")
