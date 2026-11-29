"""網頁（`bookclub/web/`）的靜態檢查：不開瀏覽器，只讀檔案確認幾個定案過的規則沒被改掉。

互動行為（收合、存檔、點按鈕）用 `tests/fake_workdir.py` 的假工作區開伺服器實際點過，見 CHANGELOG；
這支只擋「改版時不小心把定案拿掉」：步驟列每步的 AI／人工、localStorage 讀寫都包 try/catch。

獨立可跑：.venv/bin/python tests/test_web.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401 — 10-01：這支測試建的暫存資料夾跑完自己清（要在 tempfile 之前）

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB = REPO_ROOT / "bookclub" / "web"
import shutil
NODE = shutil.which("node")


def _step_defs() -> list[tuple[int, str]]:
    js = (WEB / "app.js").read_text(encoding="utf-8")
    block = js[js.index("const STEP_DEFS = ["):]
    block = block[:block.index("];")]
    return [(int(n), who) for n, who in re.findall(r'num: (\d+),.*?who: "(AI|人工)"', block)]


def test_steps_marked_ai_or_human():
    # 09-29 宇軒：0 人工、1 AI、2 人工、3 人工、4 AI、5 人工
    got = dict(_step_defs())
    want = {0: "人工", 1: "AI", 2: "人工", 3: "人工", 4: "AI", 5: "人工"}
    for n, who in want.items():
        assert got.get(n) == who, (n, got.get(n))


def test_steps_zero_to_five():
    # 09-29：原本第 5 步逐筆覆核＋第 6 步整片檢查合成第 5 步「成品檢查」
    assert [n for n, _ in _step_defs()] == [0, 1, 2, 3, 4, 5]
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert '"成品檢查"' in js and "整片檢查" not in js.split("const STEP_DEFS")[1].split("];")[0]


def test_local_storage_wrapped_in_try():
    # 私密視窗、封鎖網站資料時 localStorage 會丟例外；讀不到要當作預設值，不能讓整頁掛掉
    for name in ("app.js", "cards.js", "review.js", "finalcheck.js", "fileio.js"):
        path = WEB / name
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if "localStorage." in line:
                assert "try" in line, f"{name}：{line.strip()}"


def test_watched_only_counts_up_to_2x():
    # 09-29 宇軒：2 倍速以下播過的才算看過；不能改回用 video.played（它連快轉的也算）
    js = (WEB / "finalcheck.js").read_text(encoding="utf-8")
    assert "const FC_MAX_RATE = 2;" in js and "playbackRate <= FC_MAX_RATE" in js
    assert "fc.video.played" not in js and "v.played" not in js


def test_nav_toggle_exists():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'id="navToggle"' in html
    # 1022-1（#266）：三條線的圖示（內嵌 SVG），收合、展開都同一個，不再換成 « »
    i = html.index('id="navToggle"')
    assert "<svg" in html[i:i + 600] and "«" not in html and "»" not in html
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert '"»"' not in js and '"«"' not in js and 'b.setAttribute("aria-expanded"' in js



def test_step3_go4_button_and_confirm():
    # 09-29 宇軒：第 3 步全部通過才能按；確認視窗兩個按鈕「開始修改」「回去檢查」，預設焦點在回去檢查
    js = ((WEB / "review.js").read_text(encoding="utf-8") + (WEB / "cards.js").read_text(encoding="utf-8"))   # 10-15：卡片在 cards.js
    assert 'id="rv-go4" disabled' in js
    assert "開始修改" in js and "回去檢查" in js
    assert '#rv-confirm-back").focus()' in js
    assert 'location.hash = "#step4"' in js


def test_step5_no_product_one_line():
    # 10-15 第5步2.0 第2段（31 號設計 §6.8）：還沒有成品時一句「還沒有成品，請先到第 4 步」＋連結（霧化預覽拿掉）
    js = (WEB / "finalcheck.js").read_text(encoding="utf-8")
    assert "還沒有成品，請先到 <a href=\"#step4\">第 4 步</a>" in js and "fcPreviewHtml" not in js and "inert" not in js


def test_save_failure_banner():
    # 09-30：存檔失敗時畫面最上面紅色橫幅（寫清楚沒存到、請重新整理），沒接住的錯誤也要顯示
    js = (WEB / "app.js").read_text(encoding="utf-8")
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'id="saveError"' in html
    assert "這次修改沒存到，請重新整理" in js
    assert 'addEventListener("unhandledrejection"' in js
    post = js[js.index("async function apiPost"):js.index("function showSaveError")]
    assert "showSaveError" in post and "catch" in post   # 連不上伺服器（fetch 丟例外）也算


def test_step3_wording():
    # 09-30：主按鈕寫動作「通過」（不是狀態「未通過」）；名字卡是「不是名字，不用改」；開始前是 4 件事
    js = ((WEB / "review.js").read_text(encoding="utf-8") + (WEB / "cards.js").read_text(encoding="utf-8"))   # 10-15：卡片在 cards.js
    assert "未通過" not in js and "✓ 已通過（再按取消）" in js
    assert "保留原聲（不用改）" not in js and "不是名字，不用改" in js
    assert "3 件事" not in js and "開始前 4 件事" in js


def test_step4_stop_and_step3_readonly():
    # 09-30：第 4 步有停止按鈕、預估剩餘時間；執行中第 3 步唯讀＋上方橫幅
    app = (WEB / "app.js").read_text(encoding="utf-8")
    rv = ((WEB / "review.js").read_text(encoding="utf-8") + (WEB / "cards.js").read_text(encoding="utf-8"))   # 10-15：卡片在 cards.js
    assert 'id="btnStop"' in app and "/api/execute/stop" in app and "execEtaText" in app
    assert 'id="rv-busy"' in rv and "rvApplyReadonly" in rv and 'rv.data["AI執行中"]' in rv


def test_pick_button_left_of_path():
    # 10-08 宇軒：總覽「選影片」按鈕放在「影片」字樣右邊、路徑左邊（以前在最右邊，版面寬就看不到）；片頭片尾同一個版型
    fio = (WEB / "fileio.js").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    for fn in ("function pkRowHtml", "const row = (p) =>"):
        i = fio.index(fn)
        body = fio[i:fio.index("</tr>`", i)]
        assert body.index('class="pk-what"') < body.index('class="pk-btns"') < body.index('class="pk-file"'), fn
    assert "td.pk-file" in css and "overflow-wrap: anywhere" in css


def test_step4_eta_hidden():
    # 10-05 宇軒：網頁第 4 步的預估時間先不顯示（後端照樣算，網頁用 SHOW_EXEC_ETA 一個開關藏起來，之後好恢復）
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "const SHOW_EXEC_ETA = false;" in app
    # 每一處預估時間的文字都包在開關裡
    for frag in ("（含組裝約 21 分鐘）", "整支約 ${Math.round", "預估剩餘時間：第一句生成完才算得出來", "預估生成還要約"):
        for line in app.splitlines():
            if frag in line:
                assert "SHOW_EXEC_ETA" in line or "if (s == null)" in line or "return `預估生成還要約" in line, line
    i = app.index("function execEtaText")
    body = app[i:app.index("\n}", i)]
    assert body.index("if (!SHOW_EXEC_ETA) return") < body.index("預估剩餘時間：")


def test_no_promises_of_unbuilt_redo():
    # 09-30：第 5 步退回、第 4 步「從這裡開始」的說明要跟實際一致（一鍵只重做還沒做好；第 2 步參考音要選好）
    fc = (WEB / "finalcheck.js").read_text(encoding="utf-8")
    app = (WEB / "app.js").read_text(encoding="utf-8")
    # 10-01 第三批：一鍵只重做做好了；畫面上不再叫人照指令手動重做、也不出現指令
    assert "手動重做" not in fc and "只重做這幾張" not in app   # 1024-3（#285）：「只重做這幾張」那顆跟主要按鈕送同一個請求，拿掉；10-15 總檢查修正（1015-7）：「只重做退回的這幾筆」→「只重做這幾張」
    # 10-15 第5步2.0 第2段：「送回 AI 重做」拿掉；1025-3（#294）：第 5 步的「重做這幾張」也拿掉，改由狀態卡「到第 4 步 →」去按第 4 步的「更新成品」
    assert "送回 AI 重做" not in fc and "/api/final/sendback" not in fc
    assert "bookclub gen" not in app and "<code>${esc(it[\"建議指令\"])}" not in app
    assert "能省掉的是第 2、3 步的人工" not in app and 'id="btnAutoCode"' in app
    skill = (REPO_ROOT / "skills" / "bookclub-edit" / "SKILL.md").read_text(encoding="utf-8")
    assert "0.1.1" not in skill and "總覽選影片" in skill


def test_pick_with_system_dialog():
    # 10-07 宇軒：選影片改用系統內建的選檔視窗，頁面只留路徑；網頁資料夾瀏覽只在叫不起來或按取消時出現
    html = (WEB / "index.html").read_text(encoding="utf-8")
    app = (WEB / "app.js").read_text(encoding="utf-8")
    fio = (WEB / "fileio.js").read_text(encoding="utf-8")
    assert html.index('src="app.js"') < html.index('src="fileio.js"') < html.index('src="finalcheck.js"')
    ov = app[app.index("async function renderOverview"):app.index("async function renderPicker")]
    assert "pickCardHtml()" in ov and "bindPickCard(" in ov and "renderPicker(" not in ov
    assert '"用選的": true' in app and "pickBrowsed(" in app
    assert '"/api/pick"' in fio and "退回網頁" in fio and "pkShowFallback" in fio and "/api/copy/cancel" in fio
    # 10-08 宇軒：片頭、片尾搬到第 5 步輸出成品這一區（總覽不再有）；可以不選；這一版只先記錄、還不會接上（畫面照實說）
    assert "可以不選" in fio and "還不會接上" in fio and "feRenderExtras" in fio
    overview_rows = fio[fio.index("function pkRenderState"):fio.index("function feRenderExtras")]
    assert '"片頭"' not in overview_rows and '"片尾"' not in overview_rows and "extrasHtml" not in app
    init = fio[fio.index("async function fileOutInit"):]
    assert 'id="feExtras"' in init and 'id="pkFallback"' in init and 'id="picker"' in init
    # 10-08 宇軒：「先把片頭片尾的選取功能隱藏掉」——用開關關掉，程式留著
    assert "const SHOW_EXTRAS = false;" in fio
    fe = fio[fio.index("function feRenderExtras"):fio.index("function pkBind")]
    assert fe.index("if (!SHOW_EXTRAS)") < fe.index("box.innerHTML = `<h3")
    # 按下去馬上換字（10-08：宇軒覺得按了沒反應）
    assert "正在打開選檔視窗…" in fio
    # 第 5 步兩顆按鈕：finalcheck.js 只放容器＋呼叫（好合併），按鈕在 fileio.js
    fc = (WEB / "finalcheck.js").read_text(encoding="utf-8")
    assert 'id="fc-fileout"' in fc and "fileOutInit(" in fc
    assert "/api/final/reveal" in fio and "/api/final/to_windows" in fio and "複製成品到 Windows 的下載資料夾" in fio
    # 這兩個端點不送路徑
    for ep in ("/api/final/reveal", "/api/final/to_windows"):
        line = next(x for x in fio.splitlines() if ep in x)
        assert "{}" in line, line


def test_pick_button_always_released():
    # 1008-5：選檔視窗按取消（或叫不起來、出錯）之後，按鈕一定要恢復可以按、1.5 秒提示要清掉
    fio = (WEB / "fileio.js").read_text(encoding="utf-8")
    body = fio[fio.index("async function pkPick"):]
    body = body[:body.index("\n}\n")]
    after = body[body.index('await apiPost("/api/pick"'):]
    # 正常回來（含「取消」「退回網頁」）：先清提示、放開按鈕，才去處理退回網頁
    ok_part = after[after.index("} catch (e) {"):]
    ok_part = ok_part[ok_part.index("\n  }\n"):]
    assert ok_part.index("clearTimeout(later)") < ok_part.index('if (r["退回網頁"])')
    assert ok_part.index("btn.disabled = false") < ok_part.index('if (r["退回網頁"])')
    # 出錯：一樣放開按鈕
    err = after[after.index("} catch (e) {"):after.index("\n  }\n")]
    assert "clearTimeout(later)" in err and "btn.disabled = false" in err


def test_overview_no_horizontal_scroll():
    # 1008-5：按取消／Esc 退回網頁瀏覽時頁面不往右滑：只縱向捲、主內容區可以比內容窄、長路徑可以換行（不是硬藏橫向捲軸）
    fio = (WEB / "fileio.js").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    for line in fio.splitlines():
        if "scrollIntoView(" in line:
            assert 'inline: "nearest"' in line, line
    content = css[css.index(".content {"):]
    content = content[:content.index("}")]
    assert "min-width: 0" in content
    assert "overflow-wrap: anywhere" in css and "overflow-x: hidden" not in css.split("body")[1].split("}")[0]


def test_keep_all_voices_needs_confirm():
    # 09-30：「全部保留原聲」先跳確認視窗（會讓 N 位學員保留原聲、不換聲音），取消不變
    js = ((WEB / "review.js").read_text(encoding="utf-8") + (WEB / "cards.js").read_text(encoding="utf-8"))   # 10-15：卡片在 cards.js
    block = js[js.index('querySelectorAll(".rv-voice-all")'):]
    block = block[:block.index("}));")]
    # 1022-1（#263）：改成工具自己的視窗 uiConfirm
    assert "uiConfirm(" in block and "位學員保留原聲、不換聲音" in block
    assert block.index("uiConfirm(") < block.index('apiPost("/api/review/voice"')


def test_interface_1001():
    # 10-01 介面修改：網頁上不留「09-18 定：」這類內部備註；第 3、5 步共用同一套起訖編輯器；
    # 第 5 步紅線重畫時放在目前時間；總檢查每一列可以去第 3 步；重疊卡片沒人選時顯示「（請選）」
    import re as _re

    for name in ("app.js", "cards.js", "review.js", "finalcheck.js"):
        code = "\n".join(_re.sub(r"//.*$", "", ln) for ln in (WEB / name).read_text(encoding="utf-8").splitlines()
                         if not ln.lstrip().startswith(("*", "/*")))
        assert not _re.search(r"\d{2}-\d{2} ?定", code), name
    rv = ((WEB / "review.js").read_text(encoding="utf-8") + (WEB / "cards.js").read_text(encoding="utf-8"))   # 10-15：卡片在 cards.js
    fcjs = (WEB / "finalcheck.js").read_text(encoding="utf-8")
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "function teRender(ctx)" in rv and "teRender(rvEdCtx)" in rv and "teRender(FC_ED_CTX)" in fcjs
    assert "function rvEdSave" not in rv and "rv-ed-save" not in rv           # 舊的那一份拿掉了，只留共用的
    assert 'id="fc-head" style="left:' in fcjs and '"seeked"' in fcjs
    assert "data-fcgo" in app and "data-fcpath" in app and "rvJump(" in app and "function rvJump" in rv
    assert "（請選）" in rv and "就是這一位" in rv and "程式猜是" in rv
    assert '"primary on"' in fcjs and "已退回重做" not in fcjs   # 10-15：按過的按鈕變色，不另加字


def test_walkthrough_1001():
    """10-01 網頁走查修的幾處（只擋改版時被拿掉；行為在瀏覽器實際點過）。"""
    import shutil
    import subprocess

    app = (WEB / "app.js").read_text(encoding="utf-8")
    rv = ((WEB / "review.js").read_text(encoding="utf-8") + (WEB / "cards.js").read_text(encoding="utf-8"))   # 10-15：卡片在 cards.js
    fcjs = (WEB / "finalcheck.js").read_text(encoding="utf-8")
    assert "renderSeq" in app and "renderDone" in app                  # 很快連點兩步，不會停在慢的那一頁
    assert '["局部消音", "消音"]' in rv and '["改成老師", "改成老師"]' in rv   # 篩選加起來等於全部
    assert "fmtStamp(" in app and "fcShortStamp(" in fcjs              # 不顯示 2026-10-01T03:16:01
    assert '"剪掉（連畫面）"' in rv and "刪除點" not in fcjs            # 10-15：第 5 步卡片的類型名稱跟第 3 步同一份
    assert 'it["狀態"] === "還原" ? "不消音"' in rv
    assert "rvRuleHint(ed.kind, ed.whole, !!ed.id)" in fcjs
    assert "存逐字稿（音檔不換）" in app and "換成這個候選的新音檔" in app
    node = shutil.which("node")
    if node:   # rvFmt 不會出現「:60.0」
        fn = rv[rv.index("function rvFmt"):rv.index("function rvParseTime")]
        out = subprocess.run([node, "-e", fn + "console.log(rvFmt(3299.96, 1), rvFmt(59.97, 1), rvFmt(59.97))"],
                             capture_output=True, text=True, check=True).stdout.split()
        assert out == ["55:00.0", "1:00.0", "0:59"], out


def test_third_batch_1001():
    """10-01 第三批：畫面上的字與新按鈕（不出現專有名詞、內部編號、終端機指令）。"""
    app = (WEB / "app.js").read_text(encoding="utf-8")
    rv = ((WEB / "review.js").read_text(encoding="utf-8") + (WEB / "cards.js").read_text(encoding="utf-8"))   # 10-15：卡片在 cards.js
    fcj = (WEB / "finalcheck.js").read_text(encoding="utf-8")
    assert "重新分析（做完的會跳過）" in app                                     # 10
    assert "進階設定" in app and "伺服器埠號" not in app and "<b>settings.toml</b>" not in app   # 8
    assert "硬體編碼（Mac）" not in app and "軟體編碼" not in app and "輸出做法選項" in app
    assert "<b>匿名聲線</b>" not in app and "替代聲音" in app
    assert "聲紋分出來" not in rv and "匿名聲線" not in rv and '"霧化": "聲音霧化"' in rv
    assert "execGoCheck" not in rv and "execGoCheck" in app   # 9：10-08 流程簡化後第 3 步不再帶去第 4 步總檢查（總檢查預設略過）
    assert "第 5 步要重做：" in rv                                                   # 5
    assert "現在狀態" in app and "上次執行：" in app                               # 4
    assert "調整時間範圍" not in fcj   # 11：10-15 第 5 步改範圍改用第 3 步卡片的「改時間」（面板拿掉）
    assert "已還原的（" in rv and "刪掉這一筆" in rv and "刪掉的紀錄（" in rv       # 第三批 3
    assert "會換掉的範圍" in rv and "裡面老師的聲音都不保留" in rv                   # 第三批 1
    for old in ("老師整句生成", "學員整句生成（", "老師 AI 重念：", "剪掉片段（連畫面）"):
        assert f'"{old}' not in rv and f">{old}" not in rv, old                   # 7：統一叫法


def test_fourth_batch_1002():
    """10-02 第四批：總檢查確認過的列留著（灰色、可以取消或改答案、可以收合且記得）；退回重做換一種念法、看得出第幾版。
    畫面上不出現「種子」。"""
    app = (WEB / "app.js").read_text(encoding="utf-8")
    rv = ((WEB / "review.js").read_text(encoding="utf-8") + (WEB / "cards.js").read_text(encoding="utf-8"))   # 10-15：卡片在 cards.js
    fcj = (WEB / "finalcheck.js").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert "fc-done" in app and "tr.fc-done" in css and "已確認" in app
    assert "把確認好的收合起來" in app and "（點了展開）" in app and "FC_FOLD_KEY" in app
    assert "data-fcout" in app and "/api/review/outside" in app and "改答案" in app
    assert "換一種念法" in app and '第 ${c["第幾版"]} 版' in fcj   # 10-15：第 5 步只留「第 N 版」標籤
    assert "多半會跟上一版一樣" not in app and "生成的規則一樣" not in fcj
    assert "第 4 步總檢查不會再問這幾秒" not in rv
    for js in (app, rv, fcj):   # 畫面上的字不用「種子」
        for line in js.splitlines():
            code = line.split("//")[0]
            assert "種子" not in code, line.strip()


def test_poll_failure_shows_conn_banner_after_repeated_failures():
    """10-03 第九批（#24）：輪詢連續連不上才出「連不上伺服器」橫幅，一次失敗不跳；成功一次就收掉；
    伺服器有回應只是回錯誤不算。兩個輪詢（第 1 步、第 4 步）都接上。用 node 跑真的函式，假的 document。"""
    import shutil
    import subprocess

    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert app.count("pollFailed(e);") == 2 and app.count("pollOk();") == 2
    assert "連不上伺服器，可能已經關掉了；請回終端機看，或重新雙擊啟動" in app
    assert "/* 輪詢失敗，下一次再試 */ }" not in app and "// 輪詢失敗不中斷，下一次再試\n" not in app   # 不再靜默吞掉
    node = shutil.which("node")
    if not node:
        return
    block = app[app.index("const CONN_FAIL_LIMIT"):app.index("function esc(s)")]
    fake_dom = """
const nodes = {};
function mk(id) { return { id, hidden: true, className: "", innerHTML: "", parentNode: null,
  setAttribute() {}, nextSibling: null }; }
nodes.saveError = mk("saveError");
const body = { firstChild: null, insertBefore(el) { nodes[el.id] = el; } };
nodes.saveError.parentNode = body;
const document = { body, getElementById: (id) => nodes[id] || null, createElement: () => mk("") };
"""
    script = fake_dom + block + """
const net = Object.assign(new Error("x"), { network: true });
const out = [];
const shown = () => !!(document.getElementById("connLost") && !document.getElementById("connLost").hidden);
pollFailed(net); out.push(shown());
pollFailed(net); out.push(shown());
pollFailed(new Error("500")); out.push(shown());   // 伺服器回錯誤：不算
pollFailed(net); out.push(shown());
pollFailed(net); out.push(shown());
pollOk(); out.push(shown());
pollFailed(net); out.push(shown());
console.log(JSON.stringify(out), document.getElementById("connLost").innerHTML.includes("重新雙擊啟動"));
"""
    r = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[false,false,false,true,true,false,false] true", r.stdout


def test_step4_whole_check_folded_by_default():
    """10-08 宇軒：第 4 步「開始前總檢查」整區預設收成一行，展開狀態記在瀏覽器；硬擋的訊息放在開始執行按鈕旁邊、不收合。"""
    import json
    import shutil
    import subprocess

    app = (WEB / "app.js").read_text(encoding="utf-8")
    fn = re.search(r"^function finalCheckHtml\(.*?^\}\n", app, re.S | re.M).group(0)
    assert fn.lstrip().count('<details class="fc-whole" id="fcWhole"') == 1 and fn.rstrip().endswith("</div></details>`;\n}")
    assert "fcCheckOpen() || !!execGoCheck || !!execBackRow" in fn
    body = re.search(r"^async function renderExecuteBody\(.*?^\}\n", app, re.S | re.M).group(0)
    assert body.index('id="execBlockNear"') < body.index('<button id="btnExec"')
    assert body.count("還不能開始") == 1   # 10-09：只留按鈕上方那一塊，頁面最上面不再重複一張卡
    assert 'whole.addEventListener("toggle", () => fcSetCheckOpen(whole.open))' in app
    node = shutil.which("node")
    if not node:
        return
    pick = lambda name: re.search(rf"^function {name}\(.*?^\}}\n", app, re.S | re.M).group(0)
    fc = {"一定要處理": [{"處理好": False}] * 8, "請看一眼": [{"已看過": False}] * 24}
    script = (pick("fcFoldHeads") + pick("fcWholeHead") + pick("fcCheckOpen") + 'const FC_CHECK_OPEN_KEY = "fc-check-open";\n'
              + f"const fc = {json.dumps(fc, ensure_ascii=False)};"
              + 'console.log(JSON.stringify([fcWholeHead(fc), fcWholeHead({"一定要處理": [{"處理好": true}], "請看一眼": [{"已看過": true}]}),'
              + ' fcWholeHead({"一定要處理": [], "請看一眼": []}), fcCheckOpen()]));')
    r = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == ["建議先聽一下的地方（32 處，可以略過，第 5 步「需留意」還會列出）",
                                    "建議先聽一下的地方：都處理好了",
                                    "建議先聽一下的地方：沒有", False]   # 沒有 localStorage（讀不到）＝收合


def test_step0_moved_to_tool_menu():
    """1022-1（#267）：第 0 步不列在步驟列，收進左下角齒輪「工具設定」選單（第 3 步那顆「設定」不改名）。"""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'id="toolMenuBtn"' in html and "工具設定" in html and 'id="toolMenu"' in html and 'aria-haspopup="menu"' in html
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert 'id: "step0", num: 0, title: "初始化設定", real: true, who: "人工", nav: false' in js
    assert 'STEP_DEFS.filter((s) => s.nav !== false)' in js
    i = js.index("const TOOL_MENU = [")
    assert 'route: "step0", label: "初始化設定"' in js[i:i + 300]
    assert "<h1>0　初始化設定</h1>" not in js
    rv = (WEB / "review.js").read_text(encoding="utf-8")
    assert 'id="rv-set-btn" aria-expanded="false">設定</button>' in rv


def test_own_dialogs_replace_browser_boxes():
    """1022-1（#263）：瀏覽器內建的 confirm／prompt 全部換成工具自己的視窗（ui.js），錯誤類的 alert 也換；
    回報成功的 alert 在 1022-2（#264）改成 Toast（見 test_success_toasts）。"""
    import re
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert html.index('src="ui.js"') < html.index('src="app.js"')   # 其他程式之前載入
    ui = (WEB / "ui.js").read_text(encoding="utf-8")
    for fn in ("function uiConfirm(", "function uiPrompt(", "function uiAlert(", "showModal()", '"cancel"'):
        assert fn in ui, fn
    assert ".innerHTML" not in ui and "textContent = line" in ui   # 文字一律 textContent，不拼 HTML
    assert 'dlg.className = "rv-modal ui-dialog"' in ui and "document.body.appendChild(dlg)" in ui   # 掛在 body：第 3 步唯讀鎖不到
    assert "o.danger && cancelBtn ? cancelBtn : okBtn" in ui   # 危險動作停在取消
    others = {f: (WEB / f).read_text(encoding="utf-8") for f in ("app.js", "cards.js", "review.js", "finalcheck.js", "fileio.js")}
    for f, js in others.items():
        assert not re.search(r"(?<![\w.])confirm\(", js), f
        assert not re.search(r"(?<![\w.])prompt\(", js), f
        # 1022-2（#264）：回報成功的 alert 也改成浮動通知 uiToast，一個裸的 alert( 都不留
        assert not re.search(r"(?<![\w.])alert\(", js), (f, re.findall(r"(?<![\w.])alert\((.{0,40})", js))
    cards = others["cards.js"]
    # 重念範圍改了：兩顆按鈕直接寫做法，關掉視窗＝保留
    assert 'ok: "照新範圍重排", cancel: "保留我改的字"' in cards
    # 第 3 步唯讀時視窗裡的按鈕不在 #content 裡，鎖不到（rvApplyReadonly 只鎖 .rv2 底下）
    rv = others["review.js"]
    assert 'root.querySelectorAll("#rv-right, #rv-lower, #rv-settings, #rv-io, .rv-bar-btns")' in rv



def test_success_toasts():
    """1022-2（#264）：成功／完成的訊息改成右下角浮動通知（ui.js uiToast），5 秒自己消失、滑上去暫停、最多 3 則；
    要人接著動手的那一句（代號不夠、還有沒換到的）仍用要按「知道了」的視窗。"""
    import re
    ui = (WEB / "ui.js").read_text(encoding="utf-8")
    assert "const UI_TOAST_MS = 5000;" in ui and "const UI_TOAST_MAX = 3;" in ui
    for s in ('function uiToast(', 'uiToastEl.setAttribute("role", "status")', 'uiToastEl.setAttribute("aria-live", "polite")',
              '"mouseenter"', '"mouseleave"', '"focusin"', '"focusout"', '"關閉通知"', "prefers-reduced-motion: reduce"):
        assert s in ui, s
    toast = ui[ui.index("function uiToast("):].split("/* 1022-2（#265）")[0]
    assert ".focus(" not in toast and ".innerHTML" not in toast   # 不搶焦點、文字不拼 HTML
    css = (WEB / "style.css").read_text(encoding="utf-8")
    i = css.index(".ui-toasts {")
    assert "right: 16px" in css[i:i + 200] and "bottom: 16px" in css[i:i + 200]   # 右下角，不擋左下角齒輪
    cards = (WEB / "cards.js").read_text(encoding="utf-8")
    rv = (WEB / "review.js").read_text(encoding="utf-8")
    assert len(re.findall(r"uiToast\(", cards + rv)) == 8   # 7 處成功通知＋1022-1 審查決定的「每位學員都已經是…了」
    i = rv.index('apiPost("/api/codes/auto"')
    block = rv[i:i + 700]
    assert 'if (r["代號不夠"]) uiAlert(' in block and "剩下的請自己打一個" in block and "else uiToast(" in block
    i = rv.index('apiPost("/api/codes/convert"')
    block = rv[i:i + 700]
    assert 'r["還剩"].length) uiAlert(' in block and "else uiToast(msg)" in block
    # 錯誤一律還是視窗
    assert 'uiErrorAlert({ title: "沒有配成"' in rv and 'uiErrorAlert({ title: "沒有換成"' in rv   # 10-23 起錯誤用 uiErrorAlert



def test_button_tooltips():
    """1022-2（#265）：重要按鈕的說明改成馬上出現的提示框（ui.js，按鈕加 data-tip），拿掉原本的 title；
    停用時「為什麼不能按」、狀態標籤、時間軸、步驟列連結的 title 不動。"""
    import re
    ui = (WEB / "ui.js").read_text(encoding="utf-8")
    for s in ("const UI_TIP_DELAY_MS = 150;", 'document.addEventListener("mouseover"', 'document.addEventListener("focusin"',
              ':focus-visible', 'e.key !== "Tab"', 'setAttribute("role", "tooltip")', '"aria-describedby"', "uiTipEl.textContent = t.dataset.tip"):
        assert s in ui, s
    assert 'uiTipEl.classList.add("below")' in ui   # 上面放不下放下面
    css = (WEB / "style.css").read_text(encoding="utf-8")
    i = css.index(".ui-tip {")
    assert "font-size: 15px" in css[i:i + 400] and "pointer-events: none" in css[i:i + 400]
    web = {f: (WEB / f).read_text(encoding="utf-8") for f in ("app.js", "cards.js", "review.js", "finalcheck.js", "index.html")}
    want = {
        "cards.js": ['id="rv-isteacher" data-tip=', 'id="rv-retime" data-tip=', 'data-tip="抓錯了', 'id="rv-tai" data-tip=',
                     'id="rv-del" data-tip=', 'data-tip="聽 ', 'data-te-now="${which}" data-tip='],
        "review.js": ['id="rv-code-btn" aria-expanded="false" data-tip=', 'data-tip="有建議、還沒確認',
                      'id="rv-pass" data-tip=', 'data-tip="一位其實是兩個人'],
        "finalcheck.js": ['id="fc-pass" data-tip='],
        "app.js": ['data-fcplay="${rg[0]}|${rg[1]}" data-tip=', "b.dataset.tip = label;", 'b.setAttribute("aria-label", label)'],
        "index.html": ['data-tip="收合步驟列" aria-label="收合步驟列"', 'data-tip="工具設定" aria-label="工具設定"'],
    }
    for f, keys in want.items():
        for k in keys:
            assert k in web[f], (f, k)
    # 改了的按鈕不再同時有 title（兩個提示一起出現）
    for f, js in web.items():
        for m in re.finditer(r"<button[^>]*data-tip=[^>]*>", js):
            assert " title=" not in m.group(0), (f, m.group(0)[:120])
    assert "b.title =" not in web["app.js"]
    # 刻意不動：停用時的原因、時間軸、狀態標籤
    assert 'disabled title="${esc(fcFixOff(c, fcOld()))}"' in web["finalcheck.js"]
    assert 'id="rv-tl" title="點一下或拖拉' in web["review.js"]
    assert "btn.title = st.title;" in web["review.js"]   # 「開始 AI 修改」常常是停用的，原因留在 title



_UI_FAKE_DOM = r"""
const made = [];
function mk(tag) {
  const el = { tagName: String(tag).toUpperCase(), children: [], attrs: {}, ls: [], dataset: {}, style: {}, className: "", textContent: "",
    nodeType: 1, open: false, hidden: false, isConnected: true, offsetWidth: 100, offsetHeight: 30,
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    getBoundingClientRect: () => ({ top: 300, bottom: 330, left: 300, right: 400, width: 100, height: 30 }),
    closest(sel) { return sel === "[data-tip]" && this.dataset.tip ? this : null; }, matches: () => true, contains(k) { return k === this; },
    addEventListener(t, f, cap) { this.ls.push({ t, f, cap: !!cap }); },
    fire(t, ev) { ev = Object.assign({ type: t, defaultPrevented: false, stopped: false,
        preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; } }, ev || {});
      for (const l of this.ls.filter((x) => x.t === t)) l.f(ev); return ev; },
    append(...k) { this.children.push(...k); }, appendChild(k) { this.children.push(k); k.parentNode = this; return k; },
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return this.attrs[k] ?? null; },
    removeAttribute(k) { delete this.attrs[k]; }, remove() { this.removed = true; }, focus() {},
    showModal() { this.open = true; }, close() { if (this.open) { this.open = false; this.fire("close"); } } };
  made.push(el);
  return el;
}
global.HTMLDialogElement = function () {};
const docLs = [];
global.__openDialogs = [];
const body = { tagName: "BODY", appendChild(k) { k.parentNode = body; return k; }, contains: () => true };
global.document = { createElement: mk, createDocumentFragment: () => mk("frag"), activeElement: null, body,
  addEventListener(t, f) { docLs.push({ t, f }); }, getElementById: () => null,
  querySelectorAll: (sel) => (sel === "dialog[open]" ? global.__openDialogs : []) };
const docFire = (t, ev) => docLs.filter((l) => l.t === t).forEach((l) => l.f(Object.assign({ type: t }, ev)));
global.window = { addEventListener() {}, matchMedia: () => ({ matches: false }), innerWidth: 1000, innerHeight: 800 };
"""


def test_review_fixes_1022_1():
    """1022-1 審查修正：
    1. 別的程式直接 dlg.close()（第 3 步「點背景關掉」）時，工具視窗照樣收尾，後面排隊的視窗出得來；第 3 步那段不再綁到工具視窗
    2. 第 2 步 ←→ 切換候選：有視窗開著時不穿透
    3. Enter 按住不放的連發不算（capture 階段擋掉）
    4. README 不再寫「第 0 步」
    5. 齒輪黏在側欄底部；側欄捲動時收起選單
    6.「每位學員都已經是…了」改浮動通知"""
    import shutil
    import subprocess

    ui = (WEB / "ui.js").read_text(encoding="utf-8")
    rv = (WEB / "review.js").read_text(encoding="utf-8")
    app = (WEB / "app.js").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert 'dlg.addEventListener("close", () => close(dismissValue));' in ui   # 10-22 B9：預設 dismissValue＝cancelValue
    assert 'document.querySelectorAll(".rv-modal:not(.ui-dialog)")' in rv and 'document.querySelectorAll(".rv-modal")' not in rv
    i = app.index("// 第 2 步：← → 切換候選")
    assert 'if (document.querySelector("dialog[open]")) return;' in app[i:i + 400]
    readme = (WEB.parent.parent / "README.md").read_text(encoding="utf-8")
    assert "（見「怎麼用」第 0 步）" not in readme
    i = css.index(".sidebar-foot {")
    assert "position: sticky; bottom: 0" in css[i:i + 250]
    assert 'side.addEventListener("scroll"' in app
    i = rv.index("每位學員都已經是")
    assert "uiToast(" in rv[i - 80:i] and "uiAlert(" not in rv[i - 80:i]
    node = shutil.which("node")
    if not node:
        return
    script = _UI_FAKE_DOM + ui + """
(async () => {
  const dialogs = () => made.filter((e) => e.tagName === "DIALOG" && e.ls.length);   // 第一個是偵測有沒有 <dialog> 建的
  const p1 = uiConfirm({ title: "一" });
  const d1 = dialogs()[0];
  d1.close();                       // 像第 3 步點背景：原生關掉，沒經過 ui.js 的按鈕
  const r1 = await p1;
  const p2 = uiConfirm({ title: "二" });
  await Promise.resolve();
  const d2 = dialogs()[1];
  const opened2 = !!(d2 && d2.open);
  const rep = d2.ls.filter((l) => l.t === "keydown" && l.cap);
  const ev = { key: "Enter", repeat: true, defaultPrevented: false, stopped: false,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; } };
  rep.forEach((l) => l.f(ev));
  const ev2 = { key: "Enter", repeat: false, defaultPrevented: false, stopped: false,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; } };
  rep.forEach((l) => l.f(ev2));
  d2.close();
  const r2 = await p2;
  console.log(JSON.stringify({ r1, opened2, r2, repBlocked: ev.defaultPrevented && ev.stopped, firstPass: !ev2.defaultPrevented }));
})();
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    import json

    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got == {"r1": False, "opened2": True, "r2": False, "repBlocked": True, "firstPass": True}, got



def test_range_dialog_close_reverts_1022():
    """10-22 宇軒測 B9：「重念範圍改了」視窗按 ✕／Esc＝範圍不改、回到原本的時間；兩顆按鈕才是「重排／保留我改的字」。
    uiConfirm 加 dismiss 選項：✕、Esc、被關掉時回 dismiss 的值，跟按取消鈕（false）分開；沒給時照舊回 false"""
    import shutil
    import subprocess

    ui = (WEB / "ui.js").read_text(encoding="utf-8")
    cards = (WEB / "cards.js").read_text(encoding="utf-8")
    i = cards.index("async function rvSaveRange(")
    seg = cards[i:i + 1200]
    assert 'dismiss: null' in seg and "if (redo === null) { await cvReload(); return; }" in seg
    assert seg.index("redo === null") < seg.index('cvPost("/api/review/name"')   # 關掉視窗時不送出新範圍
    node = shutil.which("node")
    if not node:
        return
    script = _UI_FAKE_DOM + ui + """
(async () => {
  const dialogs = () => made.filter((e) => e.tagName === "DIALOG" && e.ls.length);
  const p1 = uiConfirm({ title: "一", dismiss: null });
  dialogs()[0].close();
  const r1 = await p1;
  const p2 = uiConfirm({ title: "二" });
  await Promise.resolve();
  dialogs()[1].close();
  const r2 = await p2;
  console.log(JSON.stringify({ r1, r2 }));
})();
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    import json

    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got == {"r1": None, "r2": False}, got


def test_review_fixes_1022_2():
    """1022-2 審查修正：
    1. 有視窗（showModal，最上層）開著時，浮動通知搬進那個視窗，不被蓋住；視窗關了搬回 <body>
    2. 卡片重畫後提示框對的按鈕不在畫面上了 → 收起；按任何鍵（Tab 除外）都收起
    3. 齒輪黏底蓋到側欄最底
    4. .gitignore 擋 mp4 與「假工作區/」
    5. 頁面載入就建好通知容器（live region）
    6. 觸控的事記在 docs/之後要做.md"""
    import json
    import shutil
    import subprocess

    ui = (WEB / "ui.js").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    root = WEB.parent.parent
    assert 'attributeFilter: ["open"]' in ui and "if (document.body) uiToastBox();" in ui
    i = css.index(".sidebar-foot {")
    assert "margin-bottom: -16px; padding-bottom: 16px;" in css[i:i + 300]
    gi = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "*.mp4" in gi and "假工作區/" in gi
    assert "觸控螢幕上的按鈕說明" in (root / "docs" / "之後要做.md").read_text(encoding="utf-8")
    node = shutil.which("node")
    if not node:
        return
    script = _UI_FAKE_DOM + ui + """
const out = {};
out.boxAtLoad = !!uiToastEl && uiToastEl.parentNode === body && uiToastEl.attrs["aria-live"] === "polite";
const dlg = mk("dialog"); dlg.open = true; __openDialogs = [dlg];
uiToast("在視窗裡");
out.inDialog = uiToastEl.parentNode === dlg;
__openDialogs = []; uiToastBox();      // 視窗關掉（MutationObserver 會叫 uiToastBox）
out.backToBody = uiToastEl.parentNode === body;
const b1 = mk("button"); b1.dataset.tip = "上一張卡";
uiTipShow(b1);
out.shown = uiTipEl.hidden === false && uiTipEl.textContent === "上一張卡";
docFire("keydown", { key: "Tab" });
out.tabKeeps = uiTipEl.hidden === false;
b1.isConnected = false;                  // 卡片重畫，按鈕不在了
const other = mk("button"); other.dataset.tip = "別顆";
docFire("mouseover", { target: other });   // 滑到新卡的另一顆按鈕：還沒到 0.15 秒，舊的提示框要先收
out.staleMouse = uiTipEl.hidden === true;
const b2 = mk("button"); b2.dataset.tip = "這張卡";
uiTipShow(b2);
docFire("keydown", { key: "Enter" });   // Enter 通過、快捷鍵換卡
out.keyHides = uiTipEl.hidden === true && !("aria-describedby" in b2.attrs);
const b3 = mk("button"); b3.dataset.tip = "孤兒"; b3.isConnected = false;
uiTipShow(b3);
out.noShowDetached = uiTipEl.hidden === true;
console.log(JSON.stringify(out));
"""
    r = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout.strip().splitlines()[-1])
    assert all(got.values()) and len(got) == 8, got


def test_error_alert_everywhere_1023():
    """10-23：伺服器回的錯誤一律用 uiErrorAlert（ui.js，只有「知道了」；第八輪宇軒定拿掉「複製錯誤資訊」，遇到錯誤截圖給開發者）；
    結案打包、清空間、第 4 步開始執行、輸出成品都跳錯誤視窗。"""
    import re

    ui = (WEB / "ui.js").read_text(encoding="utf-8")
    web = {f: (WEB / f).read_text(encoding="utf-8") for f in ("app.js", "cards.js", "review.js", "finalcheck.js", "fileio.js", "handoff.js")}
    for f, src in web.items():   # 伺服器回的錯誤訊息不直接用 uiAlert（交接「清掉這集」可以改正的那種例外：一般提醒）
        src = src.replace('uiAlert({ title: "還不能清掉這集", message: e.message })', "")
        src = src.replace('uiAlert({ title: "還不能放到桌面", message: e.message })', "")   # #290：舊檔被占用，關掉視窗再按就好
        assert not re.search(r"uiAlert\(\{ title: \"[^\"]+\", message: (?:e|err|e2)\.message", src), f
    for f, where in (("fileio.js", "第 5 步・結案打包"), ("fileio.js", "第 5 步・結案清空間"), ("app.js", "第 4 步・開始執行"),
                     ("finalcheck.js", "第 5 步・輸出成品")):
        assert f'where: "{where}"' in web[f], (f, where)
    assert "function uiErrorAlert(" in ui and "複製錯誤資訊" not in ui and "copy" not in ui.split("function uiErrorAlert(")[1][:300]
    harness = (WEB.parent.parent / "tests" / "web_harness.js").read_text(encoding="utf-8")
    assert "uiErrorAlert:" in harness
    readme = (WEB.parent.parent / "README.md").read_text(encoding="utf-8")
    sec = readme[readme.index("## 9. 回報與聯絡"):]
    assert "截圖傳給開發者" in sec and "複製錯誤資訊" not in sec


def test_import_errors_popup_only_when_unexpected_1023():
    """10-23（宇軒）：匯入交接包失敗——使用者自己可以改正的（選錯原片）留在匯入視窗底部紅字、不跳視窗；
    意外的（zip 壞掉、空間不夠⋯，伺服器標 `意外`）跳錯誤視窗，同一個匯入工作只跳一次；
    失敗後「開始匯入」照樣可以再按。用 web_harness 的假瀏覽器跑 handoff.js。"""
    import json
    import shutil
    import subprocess
    import tempfile

    node = shutil.which("node")
    if not node:
        return
    state = lambda err, unexpected: {"系統": "mac", "工具版本": "x", "匯入": {
        "交接包": {"路徑": "/假/包.zip", "檔名": "包.zip", "摘要": {"哪一段": "第3步", "原片檔名": "第三集.mp4"}},
        "原片": {"檔名": "第三集_別支影片.mp4", "路徑": "/假/第三集_別支影片.mp4"}, "複製": None,
        "工作": {"編號": "J1", "狀態": "失敗", "錯誤": err, "意外": unexpected}}}
    pre = ("function dlg() { const d = H.makeEl('dialog', {id: 'ho-import'}, ''); d.open = true; return d; }\n"
           "function alerts() { return H.log.filter((x) => x[0] === 'alert'); }\n")
    spec = {"前置": pre, "情境": [
        {"名稱": "原片不符", "程式": f"H.apiGetData['/api/handoff/state'] = {json.dumps(state('選的原片跟交接包記的不是同一支（大小不一樣）。', False), ensure_ascii=False)};"
                               "hoImpStarted = 'J1'; const d = dlg(); await hoRenderImport(d); await hoRenderImport(d);"
                               "return {alerts: alerts().length, red: d.innerHTML.includes('不是同一支'), "
                               "startOk: !/id=\"ho-start\" disabled/.test(d.innerHTML)};"},
        {"名稱": "zip 壞掉", "程式": f"H.apiGetData['/api/handoff/state'] = {json.dumps(state('交接包還沒下載完（或檔案壞了），請等雲端空間同步好再試。', True), ensure_ascii=False)};"
                               "hoImpStarted = 'J1'; const d = dlg(); await hoRenderImport(d); await hoRenderImport(d);"
                               "return {alerts: alerts().length, text: (alerts()[0] || [])[1] || ''};"},
        {"名稱": "別頁開的工作", "程式": f"H.apiGetData['/api/handoff/state'] = {json.dumps(state('寫檔失敗', True), ensure_ascii=False)};"
                                "hoImpStarted = null; const d = dlg(); await hoRenderImport(d); return {alerts: alerts().length};"},
    ]}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False)
    harness = WEB.parent.parent / "tests" / "web_harness.js"
    out = subprocess.run([node, str(harness), str(WEB / "handoff.js"), f.name], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["原片不符"] == {"alerts": 0, "red": True, "startOk": True}, got
    assert got["zip 壞掉"]["alerts"] == 1 and "沒有匯入" in got["zip 壞掉"]["text"], got
    assert got["別頁開的工作"] == {"alerts": 0}, got


def test_import_dialog_status_1124():
    """匯入交接包視窗（1124-3）：每格有「圖示＋文字」狀態、按鈕上方寫還差哪一步、沒選好時用 aria-disabled（不是 disabled）。"""
    import json
    import shutil
    import subprocess
    import tempfile

    node = shutil.which("node")
    if not node:
        return
    zipp = {"路徑": "/假/包.zip", "檔名": "包.zip", "摘要": {"哪一段": "第3步", "原片檔名": "甲集.mp4"}}
    vid = {"檔名": "甲集.mp4", "路徑": "/假/甲集.mp4"}
    st = lambda **k: {"系統": "mac", "工具版本": "x", "匯入": {"交接包": None, "原片": None, "複製": None, "工作": None, **k}}
    pre = "function dlg() { const d = H.makeEl('dialog', {id: 'ho-import'}, ''); d.open = true; return d; }\n"
    click = ("const d = dlg(); await hoRenderImport(d);"
             "await H.listeners.filter((x) => x.el.id === 'ho-start' && x.type === 'click').pop().fn({});"
             "const m = d.querySelector('#ho-imp-msg'); const row = d.querySelector('#ho-row-vid');"
             "return {starts: H.log.filter((x) => x[0] === 'POST' && x[1].includes('import/start')).length,"
             " msg: m.textContent, cls: m.className, hl: row.classList.contains('ho-hl')};")
    def case(name, state):
        return {"名稱": name, "程式": f"H.apiGetData['/api/handoff/state'] = {json.dumps(state, ensure_ascii=False)};"
                                 "const d = dlg(); await hoRenderImport(d); return d.innerHTML;"}
    spec = {"前置": pre, "情境": [
        case("沒選", st()),
        case("只選交接包", st(**{"交接包": zipp})),
        case("複製中", st(**{"交接包": zipp, "複製": {"狀態": "複製中", "百分比": 40}})),
        case("複製失敗", st(**{"交接包": zipp, "複製": {"狀態": "失敗", "錯誤": "空間不足"}})),
        case("都選好", st(**{"交接包": zipp, "原片": vid})),
        # 按「開始匯入」：沒選好 → 不送 API、只顯示原因並框出沒做的那一格；選好 → 送一次 start
        {"名稱": "按灰鈕", "程式": f"H.apiGetData['/api/handoff/state'] = {json.dumps(st(**{'交接包': zipp}), ensure_ascii=False)};" + click},
        {"名稱": "按亮鈕", "程式": f"H.apiGetData['/api/handoff/state'] = {json.dumps(st(**{'交接包': zipp, '原片': vid}), ensure_ascii=False)};" + click},
    ]}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False)
    harness = WEB.parent.parent / "tests" / "web_harness.js"
    out = subprocess.run([node, str(harness), str(WEB / "handoff.js"), f.name], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    a, b, c, d, e = (got[k] for k in ("沒選", "只選交接包", "複製中", "複製失敗", "都選好"))
    # 沒選：① 待辦、按鈕主色、提示還差 ①；開始匯入是 aria-disabled 不是 disabled
    assert "還沒選" in a and "還差 ①" in a and 'id="ho-zip"' in a and 'class="primary" id="ho-zip"' in a, a
    assert 'id="ho-start" aria-disabled="true"' in a and not re.search(r'id="ho-start" disabled', a), a
    # 只選交接包：① 已選（白底按鈕）、② 還沒選（主色按鈕）、提示還差 ②
    assert "已選" in b and "還差 ②：選原片" in b and 'class="primary" id="ho-vid"' in b and 'class="secondary" id="ho-zip"' in b, b
    # 複製中：② 複製中、選原片鎖住、提示等待
    assert "複製中" in c and "完成後就能開始匯入" in c and re.search(r'id="ho-vid" disabled', c), c
    # 複製失敗：② 失敗、提示重新選
    assert "複製失敗" in d and "還差 ②：重新選原片" in d and 'class="primary" id="ho-vid"' in d, d
    # 都選好：沒有「還差」、開始匯入可按
    assert "還差" not in e and re.search(r'id="ho-start"\s*>', e), e
    assert "aria-disabled" not in e and not re.search(r'id="ho-start" disabled', e), e
    # 按灰鈕：不送 start、顯示原因、框出②；按亮鈕：送一次
    g, y = got["按灰鈕"], got["按亮鈕"]
    assert g == {"starts": 0, "msg": "還要先選原片，才能開始匯入", "cls": "ho-block", "hl": True}, g
    assert y["starts"] == 1, y


def test_close_box_errors_split_1023():
    """終審 M1：結案打包／清理跟交接框同一套分流——可以改正的（找不到位置、檔案又有變動再清一次）只留紅字，
    意外的（伺服器標 `意外`、或句尾「請將錯誤訊息通知開發者。」）才跳錯誤視窗。"""
    import json
    import shutil
    import subprocess

    from bookclub import closing

    fio = (WEB / "fileio.js").read_text(encoding="utf-8")
    assert fio.count("if (clUnexpected(e)) uiErrorAlert(") == 2 and "clUnexpected({ message: failedJob" in fio
    assert closing.unexpected(closing.TMP_THERE) and closing.unexpected(closing.CLEAN_FAILED) and closing.unexpected(closing.PAUSED)
    assert not closing.unexpected(closing.PLAN_CHANGED) and not closing.unexpected("找不到這個資料夾：/x（D 槽沒插？），換個位置再試。")
    server = (WEB.parent / "server.py").read_text(encoding="utf-8")
    assert server.count("raise (Unexpected if closing.unexpected(str(e)) else ValueError)") == 3
    node = shutil.which("node")
    if not node:
        return
    i = fio.index("function clUnexpected(")
    fn = fio[i:fio.index("\n}\n", i) + 3]
    cases = [{"message": closing.PLAN_CHANGED}, {"message": "找不到這個資料夾，換個位置再試。"},
             {"message": closing.TMP_THERE}, {"message": "存的地方滿了", "data": {"意外": True}}]
    out = subprocess.run([node, "-e", fn + f"console.log(JSON.stringify({json.dumps(cases, ensure_ascii=False)}.map(clUnexpected)));"],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [False, False, True, True], out.stdout


def test_step4_block_lists_each_reason_with_step_link():
    """1024-1（#274）：「開始執行」按不下去時，按鈕上方逐條列出缺什麼，有對應步驟的附「到第 N 步」；最上面有一顆捲到那裡的按鈕。"""
    import json
    import shutil
    import subprocess

    app = (WEB / "app.js").read_text(encoding="utf-8")
    body = re.search(r"^async function renderExecuteBody\(.*?^\}\n", app, re.S | re.M).group(0)
    assert "execBlockList(pre)" in body and 'id="execBlockJump"' in body
    assert body.index('id="execBlockJump"') < body.index('id="execBlockNear"') < body.index('<button id="btnExec"')
    assert 'location.hash = `#step${b.dataset.gostep}`' in body
    assert "if (b.dataset.gosub) navSubWant = b.dataset.gosub;" in body   # 審查建議 3：第 3 步直接開「開始前 4 件事」
    assert "網頁" not in re.search(r"^function execBlockList\(.*?^\}\n", app, re.S | re.M).group(0)
    node = shutil.which("node")
    if not node:
        return
    pick = lambda name: re.search(rf"^function {name}\(.*?^\}}\n", app, re.S | re.M).group(0)
    esc = 'function esc(s) { return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }\n'
    pre = {"缺": ["a", "b", "c", "d"], "缺明細": [{"說明": "還沒選定老師參考聲音", "步驟": 2}, {"說明": "聲線", "步驟": 0},
                                                 {"說明": "硬碟<滿>", "步驟": None}, {"說明": "學員是誰", "步驟": 3, "子步驟": "prep"},
                                                 {"說明": "找不到原片影片", "步驟": None, "細節": "原本在：~/影片/假.mp4"}]}
    old = {"缺": ["舊伺服器的原文"]}   # 沒有「缺明細」：照原文列、沒有連結
    script = esc + pick("execBlockList") + f"console.log(JSON.stringify([execBlockList({json.dumps(pre, ensure_ascii=False)}), execBlockList({json.dumps(old, ensure_ascii=False)})]));"
    r = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    html, html_old = json.loads(r.stdout)
    assert html.count("<li>") == 5 and html.count("data-gostep=") == 3 and html.count("data-gosub=") == 1
    assert 'data-gostep="2">到第 2 步</button>' in html and 'data-gostep="0">到初始化設定</button>' in html
    assert 'data-gostep="3" data-gosub="prep">到第 3 步</button>' in html and "硬碟&lt;滿&gt;" in html
    assert '<div class="muted small exec-block-more">原本在：~/影片/假.mp4</div>' in html
    assert html_old.count("<li>") == 1 and "舊伺服器的原文" in html_old and "data-gostep" not in html_old

def test_step4_status_card_1024_3():
    """1024-3（#285）：第 4 步狀態卡——一句現況＋唯一一顆主要按鈕；「這次會做的事」只列真的還有事的；總檢查改名；「只重做這幾張」拿掉。"""
    import json
    import shutil
    import subprocess

    app = (WEB / "app.js").read_text(encoding="utf-8")
    body = re.search(r"^async function renderExecuteBody\(.*?^\}\n", app, re.S | re.M).group(0)
    assert "btnRedo" not in app and "只重做這幾張" not in app                     # 跟主要按鈕送出同一個請求，拿掉
    assert 'id="btnGoStep5"' in body and 'data-gostep="5"' in body              # 做完：到第 5 步
    assert 'id="btnStop"' in body and "停下來" in body                           # 跑的時候：停下來
    assert 'class="exec-detail"' in body and body.index('class="exec-detail"') < body.index('id="execLog"') < body.index('id="execStats"') + 4000
    assert body.index('<tbody id="execSteps">') > body.index('class="exec-detail"')   # 完整統計、步驟表、訊息紀錄都收進「詳細資料」
    assert "沒做第 2、3 步也能直接跑嗎？" in body and 'class="hint">從第 4 步直接開始' not in body   # 頁首長黃框改成頁尾連結
    assert 'id="execMemWarn"' in body and "怎麼辦？" in body
    assert "網頁" not in body
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert "/* 1024-3 第4步 */" in css
    node = shutil.which("node")
    if not node:
        return
    pick = lambda name: re.search(rf"^function {name}\(.*?^\}}\n", app, re.S | re.M).group(0)
    consts = "".join(re.search(rf"^const {n} = .*?;\n", app, re.S | re.M).group(0) for n in ("EXEC_STEP_STATS", "EXEC_STEP_TITLE", "EXEC_GEN_LABEL"))
    consts += re.search(r"^const EXEC_STEP_NAMES = .*?\]\];\n", app, re.S | re.M).group(0)
    esc = 'const esc = (s) => String(s == null ? "" : s);\n'
    rows = [{"類型": "老師提到名字", "做法": "x", "階段": "生成", "總數": 2, "完成": 2},
            {"類型": "學員段落", "做法": "學員重念", "階段": "生成", "總數": 4, "完成": 2, "已生成": 3},
            {"類型": "剪掉", "做法": "y", "階段": "組裝", "總數": 0, "完成": 0}]
    d = {"統計": rows, "進度": {}, "現在狀態": {"組裝": {"做好了": False, "說明": "要重新組裝"}}}
    run = {**d, "running": True, "進度": {"步驟": {"老師名字": {"狀態": "跳過"}, "學員重念": {"狀態": "進行中"}, "保留原聲學員名字": {"狀態": "還沒跑"}, "組裝": {"狀態": "還沒跑"}}}}
    redo = [{"name": "#27"}, {"name": "#69"}]
    script = (esc + consts + pick("execTaskItems") + pick("execPlain") + pick("execTasksHtml") + pick("execNowText")
              + f"const d = {json.dumps(d, ensure_ascii=False)}, run = {json.dumps(run, ensure_ascii=False)}, redo = {json.dumps(redo)};"
              + """const wait = {...run, 進度: {步驟: {老師名字: {狀態: "等待"}, 學員重念: {狀態: "等待"}, 保留原聲學員名字: {狀態: "等待"}, 組裝: {狀態: "等待"}}}};
              const reasm = {...run, 進度: {步驟: {老師名字: {狀態: "略過"}, 學員重念: {狀態: "略過"}, 保留原聲學員名字: {狀態: "略過"}, 組裝: {狀態: "進行中"}}}};
              const cut = {...d, 統計: [{類型: "學員段落", 做法: "x", 階段: "生成", 總數: 4, 完成: 1, 已生成: 4}], 現在狀態: {組裝: {做好了: true}}};
              const a = execTaskItems(d, redo, true), b = execTaskItems({...d, 統計: [rows0 = d.統計[0]], 現在狀態: {組裝: {做好了: true}}}, [], true), c = execTaskItems(run, [], true);
              console.log(JSON.stringify({ a: a.map((x) => x.title), now: execNowText("todo", d, a, redo, true), none: b, c: c.map((x) => [x.title, x.state, x.sub]),
                run: execNowText("running", run, c, [], true), wait: execTaskItems(wait, [], true).map((x) => x.title), reasm: execTaskItems(reasm, [], true).map((x) => [x.title, x.state]),
                cut: execTaskItems(cut, [], true).map((x) => x.title), plain: [execPlain("成品沒有通過驗證（sw），要重新組裝"), execPlain("x（sw、hw）y"), execPlain("保留（3 筆）")], done: execNowText("done", d, [], [], true), html: execTasksHtml(c, true) }));""")
    r = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got["a"] == ["第 5 步退回的 2 張：#27、#69", "學員聲音還差 1 段", "重新組裝成品"]   # 0／0、做好了的不列
    assert got["now"] == "第 5 步退回了 2 張要重做、有 1 段學員聲音還沒做好、成品要重新組裝。" and got["none"] == []
    assert got["c"] == [["學員重念", "doing", "3／4 句"], ["組裝成品", "todo", ""]]     # 跑的時候：跳過的不列
    assert got["run"] == "AI 執行中：現在在「學員重念」（第 1 項／共 2 項）" and got["done"] == "成品好了。"
    assert got["wait"] == ["學員重念", "組裝成品"]                                 # 開跑時每步先標「等待」：沒事做的前三步不列
    assert got["reasm"] == [["組裝成品", "doing"]]                                 # 只重新組裝：前三步「略過」不列
    assert got["cut"] == []                                                        # 中斷後快取裡已生成的不算缺
    assert got["plain"] == ["成品沒有通過驗證，要重新組裝", "xy", "保留（3 筆）"]   # 程式代號不出現在畫面上
    assert "上次沒跑完，按「繼續執行」接著做。" in body and 'id="execLastState"' in body
    assert '!pre["缺"].length ? "done" : "todo"' in body and "${dev && (redo.length" in body and "!items.length ? \"\" :" in body
    assert "進行中" in got["html"] and "等前面做完才開始" in got["html"]


def test_step3_ux_1025_2():
    """1025-2（#292、#293）第 3 步介面減量：頂部分頁與「⋯」選單、3-1 一排小步驟、3-2 卡片頂端一行／決定按鈕／清單篩選。"""
    rv = (WEB / "review.js").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    # 頂部：標題＋進度一行；分頁；右上「⋯」只放設定、快捷鍵、代號對照、分隔線、交接打包、匯入交接包；主要按鈕只留一顆
    assert 'id="rv-more-btn" aria-label="更多"' in rv and ">⋯</button>" in rv
    menu = rv[rv.index('id="rv-menu"'):rv.index("</header>")]
    order = [menu.index(x) for x in ('id="rv-set-btn"', 'id="rv-key-btn"', 'id="rv-code-btn"', 'class="rv-menu-sep"', 'id="rv-m-pack"', 'id="rv-m-imp"')]
    assert order == sorted(order)
    assert "tool-menu-hint" in menu and 'class="tool-menu rv-menu"' in rv         # 樣式沿用工具設定選單
    assert 'id="rv-go4" disabled>開始 AI 修改 →</button>' in rv and rv.count('class="primary"') >= 1
    assert 'id="rv-prep-btn">開始前 4 件事</button>' in rv and 'id="rv-cards-btn">逐筆確認</button>' in rv
    assert 'class="cl-box ho-box3"' not in rv                                      # 交接黃框拿掉
    assert 'e.key !== "Escape" || !m || m.hidden' in rv                            # Esc 關選單
    # 3-1：一排小步驟、每件底部一顆按鈕、最後一件接「開始逐筆確認」；全部照建議通過降成連結並先確認
    assert "rv-prepchips" in rv and "這一件好了 → 下一件" in rv and "開始逐筆確認 →" in rv and 'id="rv-prepundo"' in rv
    assert 'class="secondary rv-passbtn" id="rv-passall"' in rv and "筆照 AI 建議（不能自動通過的會留著）" in rv and "uiConfirm({ title: `把還沒確認的" in rv
    # 3-2：卡片頂端一行、AI 建議在文字框上面、兩顆大的、其他收成一排小字、內部代號只放提示
    card = rv[rv.index("function rvRenderCard"):rv.index("function rvPrefill")]
    assert card.index('class="rv-cardnav"') < card.index("rv-sug") < card.index('class="rv-body"') < card.index('id="rv-pass"')
    assert "rvIdTag" not in card and "rvIdTag" not in rv[rv.index("function rvRenderList"):rv.index("function rvMarkListRow")]
    assert 'class="rv-others"' in card and 'id="rv-prev"' in card and 'id="rv-next"' in card
    lst = rv[rv.index("function rvRenderList"):rv.index("function rvMarkListRow")]
    assert "count(f) > 0" in lst and "rvPassAllHtml" in lst and "rv-tostart" not in lst and "rv-foot" not in lst   # 1026-1（#297）：逐筆確認補回「全部照建議通過」
    assert "/* 1025-2 第3步 */" in css
    if not NODE:
        print("（沒有 node，略過）")
        return
    import test_cards_snapshot as cs
    spec = cs._scenarios(cs._items())[0]
    prog = """
      setup(); rv.cur = "學員段落:T003"; rv.filter = "全部"; rvRenderList();
      const all = document.getElementById("rv-lower").innerHTML;
      rv.filter = "還沒確認"; rvRenderList(); const chosen = document.getElementById("rv-lower").innerHTML;
      rvRenderCard(); const card = document.getElementById("rv-right").innerHTML;
      return {all, chosen, card, tabs: (all.match(/data-f="([^"]+)"/g) || []).length};"""
    import json, subprocess, tempfile
    spec["情境"] = [{"名稱": "清單", "程式": prog}]
    d = Path(tempfile.mkdtemp())
    (d / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    out = subprocess.run([cs.NODE, str(cs.HARNESS), ",".join(str(WEB / f) for f in cs.STEP3_FILES), str(d / "spec.json")],
                         capture_output=True, text=True, check=True)
    r = json.loads(out.stdout)
    v = r["清單"]
    assert "錯誤" not in v, v
    assert not re.search(r'class="idtag"', v["all"] + v["card"])                   # 畫面上沒有 T003 這類代號
    assert re.search(r'class="rv-when" title="編號 T003', v["card"])                # 只在滑鼠移上去的提示
    filters = re.findall(r'data-f="([^"]+)"[^>]*>[^<]*<span>(\d+)</span>', v["all"])
    assert filters and all(n != "0" or f == "全部" for f, n in filters), filters      # 0 筆的分頁不顯示
    assert 'data-f="還沒確認"' in v["chosen"]                                         # 目前選中的就算變 0 也留著
    assert v["card"].count("data-cv-pad") == 1 and "第 " in v["card"] and "筆</span>" in v["card"]


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for fn in tests:
        fn()
        print(f"✓ {fn.__name__}")
    print(f"{len(tests)}/{len(tests)} 通過")
    sys.exit(0)

