"""#55：原片不是 25 格時的提醒（server.fps_notice）。用 ffmpeg 合成幾秒小影片，不跑模型、不碰工作區。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_fps_notice.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401 — 暫存資料夾跑完自己清（要在 tempfile 之前）

import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from bookclub import server


def make(path: Path, fps: str, vf: str = "") -> Path:
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size=160x90:rate={fps}:duration=4"]
    if vf:
        cmd += ["-vf", vf]
    subprocess.run(cmd + ["-vsync", "vfr", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def main() -> None:
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        assert server.fps_notice(make(d / "a25.mp4", "25")) is None, "25 格不該提醒"
        n30 = server.fps_notice(make(d / "a30.mp4", "30"))
        assert n30 and "每秒 30 格" in n30 and "25" in n30, n30
        n2997 = server.fps_notice(make(d / "a2997.mp4", "30000/1001"))
        assert n2997 and "29.97" in n2997, n2997
        # 可變幀率：每隔幾格丟掉一格，平均約 20 格、r_frame_rate 仍標 25
        nv = server.fps_notice(make(d / "v.mp4", "25", "select='mod(n,5)'"))
        assert nv and "不固定" in nv and "平均約 20" in nv, nv   # 可變時顯示平均格數，不是 r_frame_rate
        assert "只重做" not in n30 and "不固定" not in n30, n30   # smart 拿掉了（1217-2），不再提醒別選它
        # 讀不到：不存在的檔、不是影片、None 都回 None、不報錯
        assert server.fps_notice(d / "沒有這個檔.mp4") is None
        junk = d / "junk.mp4"
        junk.write_bytes(b"not a video")
        assert server.fps_notice(junk) is None
        assert server.fps_notice(None) is None
        # 讀失敗也要快取：ffprobe 卡住或壞掉時，同一支檔不重複再讀（對抗審查建議 1）
        key = next(k for k in server._FPS_CACHE if k[0] == str(junk))
        assert server._FPS_CACHE[key] == (0.0, 0.0), server._FPS_CACHE[key]
        calls = []
        real = subprocess.run
        subprocess.run = lambda *a, **k: (calls.append(1), real(*a, **k))[1]
        try:
            server.fps_notice(junk)
        finally:
            subprocess.run = real
        assert not calls, "壞檔第二次不該再呼叫 ffprobe"
    print("fps_notice 全過")


if __name__ == "__main__":
    main()
