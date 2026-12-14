"""把采样得到的 PNG 帧变成 dashboard 能播放的 MP4。

由桌面类服务商共用：`slint-mcp` 与 `tauri-mcp` 都靠定时截图
录制，编码步骤两者完全一致。只留一份实现意味着对 ffmpeg
调用的修正 —— 像素格式、补齐、faststart 标志 —— 会抵达
每个服务商，而不是只修到某个人恰好打开的
那个文件。

"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

#: 桌面录屏的采样间隔，单位毫秒。
VIDEO_INTERVAL_MS = 200
#: 保留帧数上限，于是忘了调 `stop_video` 也不会耗尽内存。
VIDEO_MAX_FRAMES = 900


def encode_video(frames: list[bytes], interval_ms: int, *, tool: str) -> bytes:
    """PNG 帧 -> MP4，经 stdin 交给 ffmpeg。

    MP4 里的 H.264 正是 dashboard 的 `<video>` 元素能播放的。ffmpeg
    不是随包分发的，所以它缺失时会作为缺失依赖上报，而不是
    报成步骤损坏；`tool` 指出需要它的那个步骤。

    """
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise AssertionError(
            f"ffmpeg is not on PATH — `{tool}` needs it to encode the sampled "
            "frames; install it or drop the video steps"
        )
    fps = max(1, round(1000 / interval_ms))
    # 写到文件而不是管道：MP4 封装器需要回跳以补完头部，
    # 所以 `-f mp4 -` 会报 "muxer does not support non seekable
    # output"。
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "recording.mp4"
        result = subprocess.run(  # 固定 argv，不经 shell
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "image2pipe",
                "-framerate",
                str(fps),
                "-i",
                "-",
                # yuv420p + 偶数尺寸：浏览器真正能播的形式。
                "-vf",
                "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                "-pix_fmt",
                "yuv420p",
                "-c:v",
                "libx264",
                "-movflags",
                "+faststart",
                str(target),
            ],
            input=b"".join(frames),
            capture_output=True,
            check=False,
        )
        if result.returncode != 0 or not target.exists():
            detail = result.stderr.decode(errors="replace").strip()[:400]
            raise AssertionError(f"ffmpeg could not encode the frames: {detail}")
        return target.read_bytes()
