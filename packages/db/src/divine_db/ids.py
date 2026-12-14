"""基于 cuid2 的 ID 生成辅助模块。"""

from cuid2 import Cuid

_cuid = Cuid(length=24)


def new_id() -> str:
    """返回一个新的 24 字符 cuid2 字符串。"""
    return str(_cuid.generate())
