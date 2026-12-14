"""agent 测试套件共用的 pytest 设置。

让本目录下的同级辅助模块（``security_agent``、
``a11y_agent``）在 ``--import-mode=importlib`` 下可导入 —— 该模式
不会把测试目录加进 ``sys.path``（与 ``apps/api/tests/conftest.py`` 同一套做法）。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
