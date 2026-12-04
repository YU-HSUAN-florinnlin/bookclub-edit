"""1202-1（#327、#330）batch.js：純函式（GB 寫法、勾選的空間、沒打包的原因）與畫面文字、流程不變條件。
用 node 跑純函式（沒有 node 就跳過那幾條）；不開瀏覽器。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_batch_web.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401

import json
import re
import shutil
import subprocess
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "bookclub" / "web"
BP = (WEB / "batch.js").read_text(encoding="utf-8")
HO = (WEB / "handoff.js").read_text(encoding="utf-8")
NODE = shutil.which("node")


def _fn(src: str, name: str) -> str:
    m = re.search(rf"^(async )?function {name}\(.*?^\}}\n", src, re.S | re.M)
    assert m, name
    return m.group(0)


def _run(code: str):
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_pure_functions():
    if not NODE:
        return
    pre = "".join(_fn(BP, n) for n in ("bpGB", "bpNeed", "bpSkipLine"))
    got = _run(pre + """
const eps = [{"路徑": "a", "大小": 4e9}, {"路徑": "b", "大小": 7.5e9}, {"路徑": "c", "大小": 1e9}];
console.log(JSON.stringify([bpGB(12e9), bpGB(1.1e9), bpGB(3e5), bpGB(5e7), bpNeed(eps, new Set(["a", "b"]), 2e8), bpNeed(eps, new Set(), 2e8),
  bpSkipLine([{"略過碼": "未分析完"}, {"略過碼": "未分析完"}, {"略過碼": "已交出去"}, {"略過碼": "已移出"}]), bpSkipLine([])]));""")
    assert got == ["12 GB", "1.1 GB", "不到 1 MB", "50 MB", 11.7e9, 2e8, "3 集不會打包：2 集分析還沒做完、1 集已交給夥伴。", ""], got


def test_texts_follow_the_screens():
    """文字照畫面預覽：不寫「網頁」、不用「請將錯誤訊息通知開發者」、雲端寫「雲端空間」。"""
    for src in (BP, HO):
        code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)   # 檔頭說明不算畫面文字
        assert "請將錯誤訊息通知開發者" not in code and "網頁" not in re.sub(r"//.*", "", code).replace("退回網頁", "")
        assert "OneDrive" not in src
    for text in ("會打包 ${n} 集，需要約", "不想打包的集數，把勾拿掉就好。", "請至少勾一集。", "請在跳出的視窗裡，選要存放「全部專案打包」的位置。",
                 "回到勾選清單", "空間不夠，還沒開始打包", "請重選一個空間夠的位置，或在下面把要打包的集數勾少一點。", "全部專案打包中",
                 "要停止全部專案打包嗎？", "已經打包好的", "跟按之前一樣", "全部專案打包好了", "這一集還在，沒有刪掉。", "存的地方空間不夠，清出空間或換個位置再試。",   # 12/4：黃框照錯誤代碼寫（bpFailLine）
                 
                 "再試一次", "沒有打包的", "刪掉這集", "先留著", "請把這個畫面截圖傳給開發者。", "錯誤代碼", "打包紀錄.txt",
                 "這一集還沒分析完，刪掉可以空出約", "之後要做，重新選原片再分析一次就好。"):
        assert text in BP, text
    assert "打包好之後，會清掉這台的影片與暫存。" in HO and "老師收到後匯入就能檢查。" in HO and "並選原片就能接著看" in HO


def test_progress_dialog_has_no_x_and_ignores_esc():
    seg = _fn(BP, "bpProgress")
    assert 'x: false, esc: null' in seg
    # 刪掉這集：一般按鈕（不用紅色 danger）、游標先停在「先留著」
    d = _fn(BP, "bpDelete")
    assert "focusCancel: true" in d and "danger" not in d
    # 選位置時 Esc 不關（系統視窗還開著）
    assert 'esc: null' in _fn(BP, "bpPickFolder")


def test_old_clean_buttons_gone():
    assert "ho-clean" not in HO and "hoAskClean" not in HO and "clean-copy" not in HO and "clean-episode" not in HO


if __name__ == "__main__":
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for name, fn in tests:
        fn()
        print(f"✓ {name}")
    print(f"全部 {len(tests)} 個通過")
