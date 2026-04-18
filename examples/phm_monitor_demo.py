"""
兼容入口：从任意工作目录双击/运行时，将项目根加入 sys.path。

推荐直接使用（在项目根目录）：

  python -m pc_monitor.phm_main --port COM5 --baud 9600
  python -m pc_monitor.phm_main --dry-run --once
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from pc_monitor.phm_main import main

if __name__ == "__main__":
    raise SystemExit(main())
