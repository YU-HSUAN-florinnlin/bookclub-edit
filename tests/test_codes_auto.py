"""10-07 第 3 步代號：選了學員是誰就自動配、依性別配、撞名檢查、「代號對照」抽屜、卡片標題「本名（代號）」的測試。

全部假資料（`tests/fake_workdir.py` ＋假名冊），不跑模型：聲音判斷男女用寫好的假基頻。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_codes_auto.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401 — 這支測試建的暫存資料夾跑完自己清（要在 tempfile 之前）

import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import fake_workdir  # noqa: E402

_DATA = Path(tempfile.mkdtemp())
# 安娜（代號名單第一個女生名）剛好是名冊上一個人的名字：自動配要跳過、手動選要警告
(_DATA / "名冊.csv").write_text("中文名,其他寫法,性別\n小美,美美,女\n阿明,,男\n阿華,,\n阿玉,,\n安娜,,女\n", encoding="utf-8")
os.environ["BOOKCLUB_DATA_DIR"] = str(_DATA)

from bookclub import epcodes, personnames, review, students  # noqa: E402
from bookclub import turns as turns_mod  # noqa: E402
from bookclub import workdir as wd  # noqa: E402


def _new() -> Path:
    root = Path(tempfile.mkdtemp()) / "base"
    fake_workdir.make(root)
    return root / "工作區"


def _pitch(w: Path, table: dict) -> None:
    wd.write_json(students.voices_path(w), {"版本": 2, "學員": {}, "音高": table})


def test_guess_gender_threshold():
    assert students.guess_gender(118) == ("男", "高")
    assert students.guess_gender(140) == ("男", "中")
    assert students.guess_gender(155)[0] is None and students.guess_gender(178)[0] is None   # 165 ± 15 不確定
    assert students.guess_gender(185) == ("女", "中") and students.guess_gender(220) == ("女", "高")
    assert students.guess_gender(None) == (None, "估不出來")
    # 10-07 以前存的只有 hz：照 hz 現算；新存的直接用欄位
    assert students.pitch_gender({"hz": 120}) == ("男", "高")
    assert students.pitch_gender({"hz": 120, "推測性別": None, "信心": "不確定"}) == (None, "不確定")


def test_initial_auto_once_by_roster_gender_and_no_clash():
    w = _new()
    r = epcodes.auto_initial(w)
    assert r["③"] == 2
    codes = epcodes.episode_codes(w)
    assert codes["小美"] == "貝拉", "女生：名單第一個「安娜」跟名冊上的人撞名，要跳過"
    assert codes["阿明"] == "傑克", "男生從男生名單配"
    assert epcodes.auto_unchanged(w) == {"小美": "貝拉", "阿明": "傑克"}
    rows = {u["名字"]: u for u in personnames.mentioned(w)}
    assert rows["小美"]["自動配"] and rows["小美"]["已決定"], "10-07 宇軒：自動配的就算決定好，畫面只標「自動配」"
    # 名字候選的代號跟著對齊
    assert {c["canonical"]: c["代號"] for c in wd.read_json(wd.names_path(w))["candidates"]} == {"小美": "貝拉", "阿明": "傑克"}
    # 人改了 → 不再是自動配；再進一次第 3 步不會蓋回去
    personnames.decide(w, "小美", "換成代號", "克洛伊")
    assert epcodes.auto_initial(w)["已配過"]
    assert epcodes.episode_codes(w)["小美"] == "克洛伊"
    assert "小美" not in epcodes.auto_unchanged(w)
    assert {u["名字"]: (u["已決定"], u["自動配"]) for u in personnames.mentioned(w)}["小美"] == (True, False), "人改了就拿掉標示"


def test_blank_from_analysis_is_told_once_without_reassigning():
    # 12-04 #326：第 1 步分析時就配了（later），留白等進第 3 步通知一次
    w = _new()
    wd.write_json(personnames.people_path(w), {"人名": [
        {"id": f"P00{i}", "名字": n, "其他寫法": [], "是誰": "學員", "說明": "", "名冊本名": n,
         "句子": [], "次數": 1, "老師說": 1, "學員說": 0, "第一次": 30.0} for i, n in enumerate(("小美", "阿明"), 1)], "模型": "假的"})
    real = epcodes.code_gender
    epcodes.code_gender = lambda wk, n: (None, "沒依據") if n == "阿明" else real(wk, n)
    try:
        assert epcodes.auto_initial(w, later=True)["③"] == 1
        epcodes.auto_initial(w, later=True)   # 重跑分析：不能把還沒通知的吃掉
    finally:
        epcodes.code_gender = real
    assert review.page_data(w)["代號開始前已配"] is False
    personnames.decide(w, "小美", "換成代號", "克洛伊")   # 人改過的
    before = epcodes.episode_codes(w)
    r = epcodes.auto_initial(w)
    assert r["③"] == 0 and r["留白"] == ["阿明"] and r["留白原因"] == {"阿明": "沒依據"}, r
    assert epcodes.episode_codes(w) == before and before["小美"] == "克洛伊" and not before.get("阿明"), "不重配、不蓋掉"
    assert review.page_data(w)["代號開始前已配"] is True
    assert "留白" not in epcodes.auto_initial(w), "第二次不再通知"


def test_initial_waits_for_people_list():
    w = _new()
    (w / "校對" / "人名清單.json").unlink()
    (w / "名字候選.json").unlink()
    assert epcodes.auto_initial(w).get("還不能配")
    assert not (epcodes.auto_path(w).exists() and wd.read_json(epcodes.auto_path(w)).get("開始前③已配"))


def test_pick_real_name_auto_assigns_by_voice():
    w = _new()
    _pitch(w, {"學員1": {"hz": 210}, "學員2": {"hz": 118}})
    res = turns_mod.set_real_name(w, "學員2", "阿華")   # 名冊沒填性別 → 看聲音：118 Hz 男
    assert res["自動配代號"] == "傑克" and res["代號"] == "傑克"
    assert epcodes.code_gender(w, "阿華") == ("男", "聲音") and epcodes.person_gender(w, "阿華") == ("男", "聲音")
    assert epcodes.auto_unchanged(w) == {"阿華": "傑克"}
    # 人在右欄改 → 標記拿掉
    turns_mod.set_name_code(w, "阿華", "湯姆")
    assert epcodes.auto_unchanged(w) == {}
    # 已經有代號的本名不重配
    assert turns_mod.set_real_name(w, "學員2", "阿華")["自動配代號"] is None
    # 名冊有性別照名冊（小美 女）
    assert turns_mod.set_real_name(w, "學員1", "小美")["自動配代號"] == "貝拉"


def test_uncertain_voice_stays_blank_and_release():
    w = _new()
    _pitch(w, {"學員1": {"hz": 168}, "學員2": {"hz": 118}})
    assert turns_mod.set_real_name(w, "學員1", "阿玉")["自動配代號"] is None, "12-04 #326：性別沒依據＝留白，不硬配"
    assert "阿玉" not in epcodes.episode_codes(w)
    assert epcodes.code_gender(w, "阿玉") == (None, "沒依據")
    assert epcodes.pick_code(w, None, {}) is None, "性別不明不從兩性混合名單硬挑"
    assert epcodes.pick_code(w, "男", {f"x{i}": c for i, c in enumerate(epcodes.CODE_POOL_M)}) is None, "男生名單用完回 None"
    assert epcodes.pick_code(w, "女", {f"x{i}": c for i, c in enumerate(epcodes.CODE_POOL_F)}) is None, "女生名單用完也不拿男名遞補"
    # ② 改選別的本名：原本自動配、人沒改過的代號收回來
    turns_mod.set_real_name(w, "學員2", "阿華")   # 118 Hz 男聲 → 自動配
    first = epcodes.episode_codes(w)["阿華"]
    assert first in epcodes.CODE_POOL_M
    turns_mod.set_real_name(w, "學員2", "小美")   # 名冊女
    codes = epcodes.episode_codes(w)
    assert "阿華" not in codes and codes["小美"] in epcodes.CODE_POOL_F
    assert epcodes.auto_unchanged(w) == {"小美": codes["小美"]}


def test_auto_button_by_gender_and_marks():
    w = _new()
    _pitch(w, {"學員1": {"hz": 210}, "學員2": {"hz": 118}})
    t = wd.read_json(turns_mod.turns_path(w))
    t["學員"]["學員1"]["本名"], t["學員"]["學員2"]["本名"] = "阿玉", "阿華"   # 舊工作區：本名選好、還沒代號
    wd.write_json(turns_mod.turns_path(w), t)
    r = epcodes.auto_assign(w)
    codes = epcodes.episode_codes(w)
    assert r["②"] == 2 and codes["阿玉"] in epcodes.CODE_POOL_F and codes["阿華"] in epcodes.CODE_POOL_M
    assert set(epcodes.auto_unchanged(w)) >= {"阿玉", "阿華"}
    assert "安娜" not in codes.values()


def test_auto_never_touches_roster():
    # 10-07 宇軒：自動配只記這一集，不動名冊（名冊上沒有的名字、轉錯的字都一樣），不重掃名字候選
    w = _new()
    wd.write_json(personnames.people_path(w), {"人名": [
        {"id": "P001", "名字": "佳佳", "其他寫法": ["家家"], "是誰": "學員", "說明": "", "名冊本名": None,
         "句子": [], "次數": 2, "老師說": 2, "學員說": 0, "第一次": 30.0, "性別": "女"}], "模型": "假的"})   # 12-04 #326：AI 推測性別才配得到
    _pitch(w, {"學員2": {"hz": 118}})
    roster = (_DATA / "名冊.csv").read_bytes()
    cands = wd.read_json(wd.names_path(w))["candidates"]
    res = turns_mod.set_real_name(w, "學員1", "佳佳")      # 名冊上沒有
    assert res["自動配代號"] and epcodes.episode_codes(w)["佳佳"] == res["自動配代號"]
    turns_mod.set_real_name(w, "學員2", "小美美")          # 轉錯的字（名冊上也沒有）
    epcodes.auto_assign(w)
    epcodes.auto_initial(w)
    assert (_DATA / "名冊.csv").read_bytes() == roster, "自動配不能改名冊"
    assert len(wd.read_json(wd.names_path(w))["candidates"]) == len(cands), "自動配不重掃名字候選"
    assert wd.read_json(turns_mod.turns_path(w))["本名代號"]["小美美"], "只記在這一集的段落.json"


def test_code_table_labels_and_clash():
    w = _new()
    wd.write_json(personnames.people_path(w), {"人名": [
        {"id": "P001", "名字": "宜君", "其他寫法": ["怡君"], "是誰": "家人朋友", "說明": "", "名冊本名": None,
         "句子": [], "次數": 1, "老師說": 1, "學員說": 0, "第一次": 30.0}], "模型": "假的"})
    turns_mod.set_real_name(w, "學員1", "小美")
    turns_mod.set_real_name(w, "學員2", "小美")   # 兩位學員 N 同一個本名
    turns_mod.set_name_code(w, "宜君", "露西")
    tab = epcodes.code_table(w)
    rows = {r["本名"]: r for r in tab["對照"]}
    assert rows["小美"]["學員"] == ["學員1", "學員2"] and rows["小美"]["代號"] == "貝拉"
    assert rows["小美"]["來源"] == "② 學員是誰" and rows["小美"]["自動配未改過"]
    assert rows["宜君"]["其他寫法"] == ["怡君"] and rows["宜君"]["代號"] == "露西", "同一人幾種寫法合成一列"
    assert "怡君" not in rows
    assert tab["代號給了"]["貝拉"] == ["小美"]
    f = {e["代號"]: e for e in tab["名單"]["女"]}
    assert f["貝拉"]["給了"] == ["小美"] and f["艾瑪"]["給了"] == []
    assert f["安娜"]["撞名"] == ["安娜"] and tab["撞名"]["安娜"] == ["安娜"]
    assert len(tab["名單"]["女"]) == 31 and len(tab["名單"]["男"]) == 19
    assert epcodes.student_labels(w) == {"學員1": "小美（貝拉）・學員1", "學員2": "小美（貝拉）・學員2"}
    # 名冊寫法、人名清單寫法都算撞名
    sp = epcodes.name_spellings(w)
    assert sp["美美"] == "小美" and sp["怡君"] in ("宜君", "怡君")
    # GET /api/review 帶這幾欄（只讀）
    data = review.page_data(w)
    assert data["代號對照"]["對照"] and data["代號自動配未改過"]["小美"] == "貝拉"
    assert data["代號開始前已配"] is False


def test_final_labels_in_page_data():
    from bookclub import finalcheck

    w = _new()
    turns_mod.set_real_name(w, "學員1", "小美")
    assert finalcheck.page_data(w)["學員顯示名"] == {"學員1": "小美（貝拉）"}


def test_two_picks_at_once_get_different_codes():
    # 10-07 審查：② 連續快速選兩位（兩個請求同時進來），挑代號到寫入在同一把鎖裡，不會配到同一個
    import threading
    import time

    w = _new()
    _pitch(w, {"學員1": {"hz": 118}, "學員2": {"hz": 120}})
    real_spell = epcodes.name_spellings

    def slow(*a, **k):   # 挑代號那一步拖慢，沒有鎖的話兩邊都會挑到「傑克」
        time.sleep(0.3)
        return real_spell(*a, **k)

    epcodes.name_spellings = slow
    try:
        ts = [threading.Thread(target=turns_mod.set_real_name, args=(w, n, r)) for n, r in (("學員1", "阿華"), ("學員2", "阿玉"))]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    finally:
        epcodes.name_spellings = real_spell
    codes = epcodes.episode_codes(w)
    assert codes["阿華"] and codes["阿玉"] and codes["阿華"] != codes["阿玉"], codes
    assert {codes["阿華"], codes["阿玉"]} <= set(epcodes.CODE_POOL_M)


def test_stale_pitch_after_merge_is_ignored():
    # 10-07 審查：音高照學員 N 編號存；之後合併、拆開讓這位的總秒數差超過 10%，當作沒有推測
    w = _new()
    secs = wd.read_json(turns_mod.turns_path(w))["學員"]["學員2"]["秒數"]
    _pitch(w, {"學員2": {"hz": 118, "推測性別": "男", "信心": "高", "秒數": secs}})
    turns_mod.set_real_name(w, "學員2", "阿華")
    assert epcodes.person_gender(w, "阿華")[0] == "男"
    _pitch(w, {"學員2": {"hz": 118, "推測性別": "男", "信心": "高", "秒數": round(secs * 2, 1)}})
    assert epcodes.code_gender(w, "阿華") == (None, "沒依據")


def test_clash_includes_decisions_and_matched_text():
    w = _new()
    wd.write_json(personnames.decisions_path(w), {"露西": {"做法": "不用處理"}})
    data = wd.read_json(wd.names_path(w))
    data["candidates"][0]["matched_text"] = "艾瑪"
    wd.write_json(wd.names_path(w), data)
    sp = epcodes.name_spellings(w)
    assert "露西" in sp and "艾瑪" in sp
    clash = epcodes.clashes(w)
    assert "露西" in clash and "艾瑪" in clash
    assert epcodes.pick_code(w, "女", {}) == "貝拉"
    taken = {f"x{i}": c for i, c in enumerate(["貝拉", "克洛伊", "黛西"])}
    assert epcodes.pick_code(w, "女", taken) == "費歐娜", "艾瑪撞名要跳過"


def test_web_strings():
    js = ((REPO_ROOT / "bookclub" / "web" / "review.js").read_text(encoding="utf-8") + (REPO_ROOT / "bookclub" / "web" / "cards.js").read_text(encoding="utf-8"))   # 10-15：卡片在 cards.js
    for want in ('id="rv-code-btn"', 'id="rv-codes"', "rvRenderCodeMap", "截圖或分享螢幕時，這裡會露出本名",
                 "/api/codes/initial", "rvAutoTag", "rvCodeClashOk", "rvWhoHtml"):
        assert want in js, want
    assert "還沒確認</span><button" not in js and "/api/codes/confirm" not in js and "自動配的，還沒確認" not in js
    fcjs = (REPO_ROOT / "bookclub" / "web" / "finalcheck.js").read_text(encoding="utf-8")
    assert "學員顯示名" in fcjs and "fcWho(" in fcjs
    app = (REPO_ROOT / "bookclub" / "web" / "app.js").read_text(encoding="utf-8")
    assert "英文代號" not in app

def test_manual_pick_adds_name_to_roster_but_not_code():
    # 10-07 宇軒：人手動選代號（② 右欄、③「換成代號」）時，名冊上沒有的名字照樣加進名冊並補找名字，
    # 但代號不寫進名冊——舊名冊還有代號欄也留空（代號每一集可以不同，只記在這一集）
    import csv

    path = _DATA / "名冊.csv"
    saved = path.read_bytes()
    try:
        path.write_text("中文名,其他寫法,英文代號,聲線,性別\n小美,美美,,,女\n阿明,,,,男\n", encoding="utf-8")
        w = _new()
        wd.write_json(personnames.people_path(w), {"人名": [
            {"id": "P001", "名字": "佳佳", "其他寫法": ["家家"], "是誰": "學員", "說明": "", "名冊本名": None,
             "句子": [], "次數": 2, "老師說": 2, "學員說": 0, "第一次": 30.0},
            {"id": "P002", "名字": "阿德", "其他寫法": [], "是誰": "其他人", "說明": "", "名冊本名": None,
             "句子": [], "次數": 1, "老師說": 1, "學員說": 0, "第一次": 40.0}], "模型": "假的"})
        turns_mod.set_name_code(w, "佳佳", "露西")                 # ② 右欄手動選
        personnames.decide(w, "阿德", "換成代號", "湯姆")          # ③ 手動選「換成代號」
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = {r["中文名"]: r for r in csv.DictReader(f)}
        assert "佳佳" in rows and "阿德" in rows, "名字要加進名冊"
        assert rows["佳佳"]["其他寫法"] == "家家"
        assert rows["佳佳"]["英文代號"] == "" and rows["阿德"]["英文代號"] == "", "代號不能寫進名冊"
        codes = epcodes.episode_codes(w)
        assert codes["佳佳"] == "露西" and codes["阿德"] == "湯姆", "代號記在這一集"
    finally:
        path.write_bytes(saved)


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for fn in tests:
        fn()
        print(f"✓ {fn.__name__}")
    print(f"{len(tests)}/{len(tests)} 通過")
