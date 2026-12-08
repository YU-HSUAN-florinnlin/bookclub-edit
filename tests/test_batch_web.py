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
    pre = "".join(_fn(BP, n) for n in ("bpGB", "bpNeed", "bpSkipLine", "bpStopText"))
    got = _run(pre + """
const eps = [{"路徑": "a", "大小": 4e9}, {"路徑": "b", "大小": 7.5e9}, {"路徑": "c", "大小": 1e9}];
console.log(JSON.stringify([bpGB(12e9), bpGB(1.1e9), bpGB(3e5), bpGB(5e7), bpNeed(eps, new Set(["a", "b"]), 2e8), bpNeed(eps, new Set(), 2e8),
  bpSkipLine([{"名稱": "第 14 堂", "略過碼": "已交出去"}, {"名稱": "甲集", "略過碼": "未分析完"}, {"名稱": "乙集", "略過碼": "已移出"}]), bpSkipLine([{"名稱": "丙集", "略過碼": "已移出"}]),
  bpStopText({"已完成": 3, "集名": "丁集"}), bpStopText({"已完成": 4, "集名": "丁集"})[0], bpStopText(null)[0]]));""")
    assert got == ["12 GB", "1.1 GB", "不到 1 MB", "50 MB", 11.7e9, 2e8, "• 第 14 堂：已交給夥伴，這次不打包\n• 甲集：分析還沒做完，這次不打包", "",
                   ["已經打包好的 3 集會留著，也已經清掉了。", "正在打包的影片專案不會清掉，之後再按「全部專案打包…」，會從還沒打包的集數接著做。"],
                   "已經打包好的 4 集會留著，也已經清掉了。", ""], got


def test_texts_follow_the_screens():
    """文字照畫面預覽：不寫「網頁」、不用「請將錯誤訊息通知開發者」、雲端寫「雲端空間」。"""
    for src in (BP, HO):
        code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)   # 檔頭說明不算畫面文字
        assert "請將錯誤訊息通知開發者" not in code and "網頁" not in re.sub(r"//.*", "", code).replace("退回網頁", "")
        assert "OneDrive" not in src
    for text in ("會打包 ${n} 集，需要約", "不想打包的集數，把勾拿掉就好。", "請至少勾一集。", 
                 "回到勾選清單", "空間不夠，還沒開始打包", "請重選一個空間夠的位置，或在下面把要打包的集數勾少一點。", "全部專案打包中",
                 "要停止全部專案打包嗎？", "已經打包好的", "正在打包的影片專案不會清掉", "全部專案打包好了", "這一集還在，沒有刪掉。", "存的地方空間不夠，清出空間或換個位置再試。",   # 12/4：黃框照錯誤代碼寫（bpFailLine）
                 
                 "再試一次", "這次不打包的", "刪掉這集", "先留著", "請把這個畫面截圖，連同打包資料夾裡的「打包紀錄.txt」一起傳給開發者。", "請把這個畫面截圖傳給開發者。", "錯誤代碼", "打開資料夾",
                 "這一集還沒分析完，刪掉可以空出約", "之後要做，重新選原片再分析一次就好。"):
        assert text in BP, text
    for t in ("打包好之後，會清掉這台的影片與暫存。", "• 判斷紀錄會留著", "• 半成品都會放入打包檔中"):
        assert t in HO, t
    for gone in ("老師收到後匯入就能檢查。", "並選原片就能接著看", "總覽上這一集會標"):
        assert gone not in HO, gone   # 12/5 #1：確認視窗精簡


def test_import_go_buttons():
    """12/5 #2：匯入完成的按鈕看包的進度，不一律「到第 5 步」。"""
    if not NODE:
        return
    got = _run(_fn(HO, "hoImportGoButtons") + """
const f = (r) => hoImportGoButtons(r).map((b) => b.go + ":" + b.label);
console.log(JSON.stringify([f({"哪一段": "第5步", "去哪一步": "step5"}), f({"哪一段": "第3步", "去哪一步": "step5"}), f({"哪一段": "第3步", "去哪一步": "step3"}),
  f({"哪一段": "第5步", "去哪一步": "step3"}), f({}), f({"去哪一步": "step5"}), f(null)]));""")
    s3 = ["step3:到第 3 步檢查修改需求", "step4:到第 4 步做 AI 修改"]
    assert got == [["step5:到第 5 步檢查成品"], s3, s3, s3, ["overview:回總覽"], ["overview:回總覽"], ["overview:回總覽"]], got


def test_busy_pick_restores():
    """12/5 #5：uiBusyPick 按下去灰掉、改字，成功、取消、出錯都還原。"""
    if not NODE:
        return
    UI = (WEB / "ui.js").read_text(encoding="utf-8")
    got = _run(_fn(UI, "uiBusyPick") + """
(async () => {
  const mk = () => ({ disabled: false, textContent: "選存放位置…" });
  const out = [];
  let b = mk(), seen;
  await uiBusyPick([b], "忙", async () => { seen = [b.disabled, b.textContent]; return 1; });
  out.push(seen, [b.disabled, b.textContent]);
  b = mk(); const says = [];
  try { await uiBusyPick([b, null], "忙", async () => { throw new Error("x"); }, (t) => says.push(t)); } catch (e) { out.push("err"); }
  out.push([b.disabled, b.textContent], says);
  console.log(JSON.stringify(out));
})();""")
    assert got == [[True, "忙"], [False, "選存放位置…"], "err", [False, "選存放位置…"], ["忙", ""]], got


def test_pick_folder_closed_or_cancelled_never_starts():
    """12/5 #5：等系統視窗時鎖住按鈕與勾選框；工具視窗已關掉、或按取消，之後回來的位置不開始打包。"""
    if not NODE:
        return
    UI = (WEB / "ui.js").read_text(encoding="utf-8")
    got = _run(_fn(UI, "uiBusyPick") + _fn(BP, "bpPickFolder") + """
(async () => {
  const out = [];
  for (const [reply, closeMidway] of [[{"路徑": "/x"}, false], [{"路徑": "/x"}, true], [{"取消": true}, false], [{"退回網頁": true}, true]]) {
    const go = { disabled: false, textContent: "選" }, box = { disabled: false };
    const ctl = { closed: false, body: { querySelectorAll: () => [box] }, close() { this.closed = true; } };
    const calls = [];
    global.bpRun = () => calls.push("run");
    global.bpTyped = () => calls.push("typed");
    global.apiPost = async () => { calls.push(go.disabled && box.disabled); if (closeMidway) ctl.closed = true; return reply; };
    await bpPickFolder({}, ctl, go);
    out.push(calls.concat([go.disabled, box.disabled]));
  }
  console.log(JSON.stringify(out));
})();""")
    assert got == [[True, "run", False, False], [True, False, False], [True, False, False], [True, False, False]], got


def test_single_pack_choose_folder_never_starts_when_closed_left_or_cancelled():
    """審查建議 4：單集「交接打包」的 #ho-pack handler——視窗關掉、離開頁面後回來的位置不呼叫打包開始；取消時留在視窗；選好才開始。"""
    if not NODE:
        return
    m = re.search(r"    const choose = async \(\) => \{.*?\n    \};\n", HO, re.S)
    assert m, "找不到 choose"
    UI = (WEB / "ui.js").read_text(encoding="utf-8")
    got = _run(_fn(UI, "uiBusyPick") + """
const esc = (x) => String(x);
(async () => {
  const out = [];
  // [回覆, 等待時視窗被關掉, 等待時離開頁面, 沒有系統視窗, 要丟錯]
  for (const [reply, closeMidway, leave, noSys, boom] of [
      [{"路徑": "/x"}, false, false, false, false], [{"路徑": "/x"}, true, false, false, false], [{"路徑": "/x"}, false, true, false, false],
      [{"取消": true}, false, false, false, false], [{"退回網頁": true, "說明": "請打路徑"}, false, false, false, false],
      [{"路徑": "/x"}, false, false, true, false], [{"路徑": "/x"}, false, false, false, true]]) {
    const calls = [];
    global.location = { hash: "#a" };
    const at = "#a";
    const d = { "系統視窗": !noSys };
    const go = { disabled: false, textContent: "選存放位置…" };
    const ctl = { closed: false, close() { this.closed = true; calls.push("close"); } };
    const msg = { innerHTML: "" };
    const typed = (t) => calls.push("typed:" + (t || ""));
    const start = (p) => calls.push("start:" + p);
    global.apiPost = async () => { if (closeMidway) ctl.closed = true; if (leave) location.hash = "#b"; if (boom) throw new Error("壞了"); return reply; };
    const run = new Function("d", "ctl", "go", "at", "typed", "start", "msg", "uiBusyPick", "apiPost", "location", "esc",
      "return (" + CHOOSE + ");");
    await run(d, ctl, go, at, typed, start, msg, uiBusyPick, apiPost, location, esc)();
    out.push([calls.join(","), go.disabled, go.textContent, !!msg.innerHTML]);
  }
  console.log(JSON.stringify(out));
})();""".replace("CHOOSE", json.dumps(m.group(0).strip().removeprefix("const choose = ").removesuffix(";"))))
    assert got == [["close,start:/x", False, "選存放位置…", False],
                   ["", False, "選存放位置…", False],
                   ["close", False, "選存放位置…", False],
                   ["", False, "選存放位置…", False],
                   ["close,typed:請打路徑", False, "選存放位置…", False],
                   ["close,typed:系統的選資料夾視窗關掉了，打要存交接包的資料夾路徑：", False, "選存放位置…", False],
                   ["close", False, "選存放位置…", True]], got
    seg = m.group(0)
    assert seg.index("ctl.closed || r[\"取消\"]") < seg.index("start(r[\"路徑\"])"), "先擋關掉／取消，才開始打包"


def test_stop_ask_close_means_keep_packing():
    """12/5 #6：停止確認視窗的 ✕、Esc 等於「繼續打包」，「停止」鈕要能再按。"""
    seg = _fn(BP, "bpProgress")
    assert "esc: () => keepGoing()" in seg and "closeAsk(); stop.disabled = false;" in seg


def test_progress_dialog_has_no_x_and_ignores_esc():
    seg = _fn(BP, "bpProgress")
    assert 'x: false, esc: null' in seg
    # 刪掉這集：一般按鈕（不用紅色 danger）、游標先停在「先留著」
    d = _fn(BP, "bpDelete")
    assert "focusCancel: true" in d and "danger" not in d
    # 選位置時按鈕灰掉
    assert "uiBusyPick" in _fn(BP, "bpPickFolder") and "正在開啟選資料夾視窗…" in _fn(BP, "bpPickFolder")
    # 12/5 #6：停止確認視窗跟著輪詢更新，批次自己做完時收掉它
    assert "bpStop.update(job)" in seg and "bpCloseStop()" in seg


def test_old_clean_buttons_gone():
    assert "ho-clean" not in HO and "hoAskClean" not in HO and "clean-copy" not in HO and "clean-episode" not in HO


if __name__ == "__main__":
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for name, fn in tests:
        fn()
        print(f"✓ {name}")
    print(f"全部 {len(tests)} 個通過")
