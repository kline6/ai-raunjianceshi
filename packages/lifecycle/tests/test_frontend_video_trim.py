"""生成的前端测试必须内联 ffmpeg 前导空白修剪器。

该辅助函数位于模板字符串里（生成的 TCxxx.py 是独立文件 —
不在运行时 import divine_lifecycle），所以无法直接 import 并
检验。我们断言渲染出的模板正确接通了它：
ffmpeg 缺失时优雅守卫，以及对采集到的视频路径施加修剪。

"""

from __future__ import annotations

from divine_lifecycle.exporters.frontend import _HEADER, _RUNNER


def test_header_defines_trimmer_with_optional_ffmpeg_guard() -> None:
    assert "def _trim_leading_blank(src):" in _HEADER
    # ffmpeg 是可选项 —— 缺失时应为空操作，而不是崩溃。
    assert 'shutil.which("ffmpeg") is None' in _HEADER
    assert "return src" in _HEADER


def test_runner_trims_the_collected_video() -> None:
    assert "_video = _trim_leading_blank(_video)" in _RUNNER
    assert '"video": _video,' in _RUNNER
