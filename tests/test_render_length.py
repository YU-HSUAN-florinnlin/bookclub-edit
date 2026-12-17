"""#346：組裝成品長度——原片是 25、30、29.97 格或可變幀率，剪點與停格很多時，成品畫面格數都要等於預期格數。

用 ffmpeg 合成幾十秒的小影片（不跑模型、不碰工作區）。測試句子與資料全部自編。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_render_length.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401 — 暫存資料夾跑完自己清（要在 tempfile 之前）

import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from bookclub import render

DUR = 40


def _src(w: Path, name: str) -> Path:
    out = w / f"{name}.mp4"
    base = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi"]
    if name == "vfr":     # 每 10 格丟掉 2 格：時間戳不等距的可變幀率
        cmd = base + ["-i", f"testsrc2=size=96x72:rate=30:duration={DUR}", "-vf",
                      "select='lt(mod(n,10),3)+gt(mod(n,10),4)'", "-fps_mode", "passthrough", "-c:v", "libx264", str(out)]
    else:
        rate = {"25": "25", "30": "30", "2997": "30000/1001"}[name]
        cmd = base + ["-i", f"testsrc2=size=96x72:rate={rate}:duration={DUR}", "-c:v", "libx264", str(out)]
    subprocess.run(cmd, check=True)
    return out


def _plist(ncuts: int):
    rnd = random.Random(7)
    cuts, pos = [], 1.0
    for _ in range(ncuts):
        pos += rnd.uniform(0.3, 0.8)
        ln = rnd.randint(3, 20) / 25
        cuts.append((round(pos * 25) / 25, round((pos + ln) * 25) / 25))
        pos += ln
    freezes = [{"at": t, "dur": d} for t, d in ((3.0, 0.4), (10.0, 0.8), (20.0, 1.2))]
    return render.pieces(0, DUR, cuts, freezes)


def _check(w: Path, name: str, ncuts: int):
    video = _src(w, name)
    pl = _plist(ncuts)
    exp = render.output_length(pl)
    aud = w / "a.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=d={exp:.3f}:r=16000", str(aud)], check=True)
    dst = w / f"out_{name}_{ncuts}.mp4"
    render.render_full(video, {"範圍": [0, DUR], "模糊": None}, pl, aud, dst, "sw")
    v = render.verify(dst, exp, [])
    assert v["畫面格數"] == v["預期格數"], (name, ncuts, v)
    assert abs(v["長度誤差秒"]) < 0.04 and abs(v["聲畫差秒"]) < 0.04, (name, ncuts, v)


def test_full_length_exact_all_rates():
    if not shutil.which("ffmpeg"):
        return
    with tempfile.TemporaryDirectory() as d:
        w = Path(d)
        for name in ("25", "30", "2997", "vfr"):
            for n in (3, 40):
                _check(w, name, n)


def test_range_ends_at_source_end():
    """b 比影片畫面軌長 0.2 秒（預設範圍取逐字稿長度，會發生）：轉格後少格時補到預期格數（對抗審查建議 1）。"""
    global DUR
    if not shutil.which("ffmpeg"):
        return
    old = DUR
    try:
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            for name in ("30", "2997", "vfr"):
                DUR = 29.8
                video = _src(w, name)
                DUR = 30
                pl = render.pieces(0, 30.0, [(5.0, 6.0), (10.0, 10.4)], [{"at": 15.0, "dur": 0.6}])
                exp = render.output_length(pl)
                aud = w / "a.wav"
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=d={exp:.3f}:r=16000", str(aud)], check=True)
                dst = w / f"end_{name}.mp4"
                render.render_full(video, {"範圍": [0, 30.0], "模糊": None}, pl, aud, dst, "sw")
                v = render.verify(dst, exp, [])
                assert v["畫面格數"] == v["預期格數"], (name, v)
    finally:
        DUR = old


def test_piece_frames_sum_matches_expected():
    pl = _plist(30)
    fr = render.piece_frames(pl)
    assert sum(n + fz for _, n, fz in fr) == round(render.output_length(pl) * render.FPS)


def test_piece_frames_unsnapped_freeze_and_tiny_piece():
    pl = [{"src": [0.0, 1.0], "freeze": 0.33}, {"src": [1.0, 1.01], "freeze": 0.0}, {"src": [2.0, 3.0], "freeze": 0.0}]
    fr = render.piece_frames(pl)
    assert sum(n + fz for _, n, fz in fr) == round(render.output_length(pl) * render.FPS)
    assert all(n >= 0 and fz >= 0 for _, n, fz in fr)


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("ok", k)
