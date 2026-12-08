"""12-04 #326 舊集數「依性別重新檢查代號」（bookclub/codefix.py）：
只處理自動配、人沒改過的；性別相反才換；新代號只從這一集從沒用過的挑；套用前備份；文字裡的舊代號一起換；手動的絕不動。
全部假資料，補性別的 Claude 呼叫換成假的。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_codefix.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401 — 要在 tempfile 之前

import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import fake_workdir  # noqa: E402

_DATA = Path(tempfile.mkdtemp())
(_DATA / "名冊.csv").write_text("中文名,其他寫法,性別\n小美,,女\n阿明,,男\n大雄,,男\n阿華,,\n", encoding="utf-8")
os.environ["BOOKCLUB_DATA_DIR"] = str(_DATA)

from bookclub import codefix, epcodes, personnames, review  # noqa: E402
from bookclub import turns as turns_mod  # noqa: E402
from bookclub import workdir as wd  # noqa: E402

_CALLS = []
personnames.fill_genders = lambda workdir, **k: _CALLS.append(workdir) or {"補了": 0, "不確定": 0, "失敗": False}   # 假的，不問 Claude


def _seed() -> Path:
    root = Path(tempfile.mkdtemp()) / "base"
    fake_workdir.make(root)
    w = root / "工作區"
    tp = turns_mod.turns_path(w)
    t = wd.read_json(tp)
    t["學員"]["學員1"]["本名"], t["學員"]["學員2"]["本名"] = "小美", "阿華"
    t["本名代號"] = {"小美": "傑克", "阿華": "安娜"}   # 小美（女）配到男名、阿華沒性別依據
    for p in t["學員"].values():
        p["代號"] = t["本名代號"].get(p.get("本名"))
    t["段落"][0]["原文"] = "我是小美，旁邊坐著阿明，還有大雄。"   # 實際流程：原文提到本名，工具才把代號寫進校對稿
    t["段落"][0]["校對稿"] = "我是傑克，旁邊坐著貝拉，還有黛西。"
    t["段落"][1]["校對稿"] = "安娜說的"
    for p, who in zip(t["段落"][:2], ("學員1", "學員2")):   # 有代號校對稿的是學員段落（老師的段落第 3 步沒有卡片）
        p["說話者"] = who
    wd.write_json(tp, t)
    wd.write_json(epcodes.auto_path(w), {"自動配": {"小美": "傑克", "阿華": "安娜"}, "依據": {"小美": "", "阿華": ""}})
    wd.write_json(personnames.decisions_path(w), {
        "阿明": {"做法": "換成代號", "代號": "貝拉", "同一人": None, "自動配": True},   # 男生配到女名、自動配
        "大雄": {"做法": "換成代號", "代號": "黛西", "同一人": None}})               # 男生配到女名、人手動選的 → 絕不動
    wd.write_json(review.name_decisions_path(w), {"N001": {"改稿": "請貝拉分享，黛西也是。"}})
    epcodes.sync(w)
    return w


def _bytes(w: Path) -> dict[str, bytes]:
    return {str(p.relative_to(w)): p.read_bytes() for p in sorted(w.rglob("*.json")) if "備份" not in p.parts}


def test_preview_lists_without_writing():
    w = _seed()
    before = _bytes(w)
    r = codefix.recheck_codes(w)
    assert len(_CALLS) == 1 and r["備份"] is None and r["已換"] == 0
    by = {c["本名"]: c for c in r["清單"]}
    assert set(by) == {"小美", "阿明"}, r
    assert by["小美"]["舊"] == "傑克" and by["小美"]["性別"] == "女" and by["小美"]["依據"] == "名冊"
    assert by["小美"]["新"] in epcodes.CODE_POOL_F and by["阿明"]["新"] in epcodes.CODE_POOL_M
    assert [k["本名"] for k in r["保留"]] == ["阿華"] and r["保留"][0]["代號"] == "安娜" and r["保留"][0]["原因"] == "沒依據"
    assert "大雄" not in by and all(k["本名"] != "大雄" for k in r["保留"]), "人手動選的不列、不動"
    assert _bytes(w) == before, "預覽不寫任何檔"


def test_apply_swaps_codes_and_texts_with_backup():
    w = _seed()
    prev = codefix.recheck_codes(w)
    new_by = {c["本名"]: c["新"] for c in prev["清單"]}
    olds = {"傑克", "貝拉", "安娜", "黛西"}
    assert not set(new_by.values()) & olds, "新代號不能是這一集用過的或剛放出來的舊代號"
    before_dec = wd.read_json(personnames.decisions_path(w))
    r = codefix.recheck_codes(w, apply=True)
    assert r["已換"] == 2 and r["備份"] and (w / r["備份"] / "校對" / "段落.json").exists()
    assert "傑克" in (w / r["備份"] / "校對" / "段落.json").read_text(encoding="utf-8"), "備份是換之前的"
    codes = epcodes.episode_codes(w)
    assert codes["小美"] == new_by["小美"] and codes["阿明"] == new_by["阿明"]
    assert codes["阿華"] == "安娜" and codes["大雄"] == "黛西", "沒依據的、手動的不動"
    # 文字：校對稿、老師名字的改稿裡的舊代號全換成新的；沒換的人的代號還在
    t = wd.read_json(turns_mod.turns_path(w))
    txt = t["段落"][0]["校對稿"]
    assert new_by["小美"] in txt and new_by["阿明"] in txt and "傑克" not in txt and "貝拉" not in txt and "黛西" in txt
    assert t["段落"][1]["校對稿"] == "安娜說的"
    nd = wd.read_json(review.name_decisions_path(w))["N001"]["改稿"]
    assert new_by["阿明"] in nd and "貝拉" not in nd and "黛西" in nd
    assert t["本名代號"]["小美"] == new_by["小美"] and all(p["代號"] == new_by["小美"] for p in t["學員"].values() if p.get("本名") == "小美")
    dec = wd.read_json(personnames.decisions_path(w))
    assert dec["阿明"]["代號"] == new_by["阿明"] and dec["阿明"]["自動配"] and dec["阿明"]["自動配依據"] == "名冊"
    assert dec["大雄"] == before_dec["大雄"]
    # 自動配標記跟著新代號（還是「自動配、人沒改過」），依據記名冊
    assert epcodes.auto_unchanged(w)["小美"] == new_by["小美"] and epcodes.auto_basis(w)["小美"] == "名冊"
    # 名字候選的代號對齊
    assert {c["canonical"]: c["代號"] for c in wd.read_json(wd.names_path(w))["candidates"] if c["canonical"] in new_by}.items() <= {**codes}.items()
    # 再跑一次：沒有要換的
    again = codefix.recheck_codes(w)
    assert again["清單"] == [] and [k["本名"] for k in again["保留"]] == ["阿華"]


def test_same_person_alias_does_not_block_text_swap():
    # 同一人的別名共用一個代號：舊代號的文字照樣換（propagate 不把別名當成兩個人共用舊代號）
    w = _seed()
    dec = wd.read_json(personnames.decisions_path(w))
    dec["美美"] = {"做法": "是上面的學員", "同一人": "小美", "代號": None}
    wd.write_json(personnames.decisions_path(w), dec)
    r = codefix.recheck_codes(w, apply=True)
    new = next(c["新"] for c in r["清單"] if c["本名"] == "小美")
    t = wd.read_json(turns_mod.turns_path(w))
    assert new in t["段落"][0]["校對稿"] and "傑克" not in t["段落"][0]["校對稿"]
    assert not any(p.get("代號改過") for p in t["段落"])


def test_teacher_paragraph_not_counted_or_marked():
    # 老師的段落第 3 步看不到：不能標要再看、不算進預覽；能換的照換
    w = _seed()
    tp = turns_mod.turns_path(w)
    t = wd.read_json(tp)
    t["段落"][1]["說話者"] = "老師"
    t["段落"][1]["原文"] = "昨天看了傑克的故事，小美也看了。"
    t["段落"][1]["校對稿"] = "昨天看了傑克的故事，傑克也看了。"
    wd.write_json(tp, t)
    before = next(c for c in codefix.recheck_codes(w)["清單"] if c["本名"] == "小美")
    assert before["不換格數"] == 0 and before["要再看格數"] == 0 and not before["部分格子不換"], before
    r = codefix.recheck_codes(w, apply=True)
    p = wd.read_json(tp)["段落"][1]
    assert p["校對稿"] == "昨天看了傑克的故事，傑克也看了。" and not p.get("代號改過"), p
    assert all(x["卡片"] != f"學員段落:{p['id']}" for x in r.get("要再看") or []), r


def test_pool_exhausted_keeps_old_code():
    w = _seed()
    used = {f"用{i}": c for i, c in enumerate(c for c in epcodes.CODE_POOL_F if c != "貝拉")}   # 女名單只剩舊代號「貝拉」
    t = wd.read_json(turns_mod.turns_path(w))
    t["本名代號"].update(used)
    wd.write_json(turns_mod.turns_path(w), t)
    r = codefix.recheck_codes(w)
    assert {k["本名"]: k["原因"] for k in r["保留"]}.get("小美") == "女名用完"
    assert all(c["本名"] != "小美" for c in r["清單"])


def test_server_route_preview_then_apply():
    import json
    import threading
    import urllib.request

    from bookclub import server as srv

    w = _seed()
    httpd = srv.BookclubServer(("127.0.0.1", 0), srv.Handler, workdir=w, video=None)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def post(body):
        req = urllib.request.Request(base + "/api/codes/recheck", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    try:
        a = post({"套用": False})
        assert len(a["清單"]) == 2 and a["備份"] is None and epcodes.episode_codes(w)["小美"] == "傑克"
        b = post({"套用": True})
        assert b["已換"] == 2 and b["備份"] and epcodes.episode_codes(w)["小美"] != "傑克"
        assert post({"套用": False})["清單"] == []
    finally:
        httpd.shutdown()
        httpd.server_close()


# ---------- 審查後修正（#326 修正單 F1） ----------

def _mark_case():
    """小美（女）自動配到男名「馬克」；逐字稿裡有「馬克杯」「馬克思主義」這種一般詞。全部虛構。"""
    root = Path(tempfile.mkdtemp()) / "base"
    fake_workdir.make(root)
    w = root / "工作區"
    tp = turns_mod.turns_path(w)
    t = wd.read_json(tp)
    t["學員"]["學員1"]["本名"] = "小美"
    t["本名代號"] = {"小美": "馬克"}
    t["學員"]["學員1"]["代號"] = "馬克"
    a, b = t["段落"][0], t["段落"][1]
    a["說話者"] = b["說話者"] = "學員1"
    a["原文"], a["校對稿"] = "小美說他昨天買了一個馬克杯。", "馬克說他昨天買了一個馬克杯。"   # 原文本來就有「馬克」二字
    b["原文"], b["校對稿"], b["已確認"] = "小美先開始分享。", "馬克先開始分享。", True        # 馬克是代號換進去的
    wd.write_json(tp, t)
    mp = wd.merged_transcript_path(w)
    m = wd.read_json(mp)
    m["sentences"][0]["text"] = "大家也用馬克杯喝茶，馬克思主義先不談。"
    wd.write_json(mp, m)
    sp = wd.speakers_path(w)
    sd = wd.read_json(sp)
    sd["sentences"][0]["text"] = m["sentences"][0]["text"]
    wd.write_json(sp, sd)
    wd.write_json(epcodes.auto_path(w), {"自動配": {"小美": "馬克"}, "依據": {"小美": "名冊"}})
    wd.write_json(review.review_path(w), {
        "重疊": {"O1": {"老師文字": "大家看這本書，我也用馬克杯喝茶，馬克說了一句"}},
        "人工重疊": [{"id": "O1", "start": 0.5, "end": 2.0}],
        "人工名字": [{"id": "M1", "start": 0.0, "end": 3.6, "整段文字": "請馬克克制一下，馬克思主義先不談", "代號": "馬克",
                  "matched_text": "小美", "老師整段": True}]})
    epcodes.sync(w)
    return w


def test_substring_in_original_is_not_swapped_but_marked_review():
    w = _mark_case()
    pre = codefix.recheck_codes(w)
    c = pre["清單"][0]
    assert c["本名"] == "小美" and c["舊"] == "馬克" and c["新"] in epcodes.CODE_POOL_F
    assert c["文字命中"] == 1 and c["原文本來就有"] >= 4, c   # 只有 T002 那句會換；T001、重疊、人工整段原文本來就有
    assert c["部分格子不換"] is True and c["不換格數"] == 3 and c["要再看格數"] == 3, c
    assert len(c["上下文"]) == 1 and c["上下文"][0] == "【馬克】先開始分享。", c["上下文"]
    assert 1 <= len(c["不換的上下文"]) <= 3 and all(len(x) <= 8 + 8 + len("【馬克】") for x in c["不換的上下文"])
    assert "小美" not in str(c["上下文"]) + str(c["不換的上下文"]), "不印學員本名"
    r = codefix.recheck_codes(w, apply=True, expected=pre["清單"])
    assert r["已換"] == 1 and r["ok"]
    new = c["新"]
    t = wd.read_json(turns_mod.turns_path(w))
    assert t["段落"][0]["校對稿"] == "馬克說他昨天買了一個馬克杯。", "原文本來就有的格子不換"
    assert t["段落"][0]["已確認"] is False and "馬克" in t["段落"][0]["代號改過"]
    assert t["段落"][1]["校對稿"] == f"{new}先開始分享。" and t["段落"][1]["已確認"] is True
    rv = wd.read_json(review.review_path(w))
    assert rv["重疊"]["O1"]["老師文字"] == "大家看這本書，我也用馬克杯喝茶，馬克說了一句"
    assert rv["人工名字"][0]["整段文字"] == "請馬克克制一下，馬克思主義先不談" and "杯" in t["段落"][0]["校對稿"]
    assert rv["人工名字"][0]["代號"] == new, "人工補的名字指的是這個人：代號跟著他"
    ids = {x["id"]: x for x in r["要再看"]}
    assert "T001" in ids and ids["T001"]["處數"] == 2 and any(x["卡片"].startswith("重疊:") for x in r["要再看"])
    assert any(x["卡片"].startswith("名字:") for x in r["要再看"])
    assert epcodes.episode_codes(w)["小美"] == new and epcodes.auto_unchanged(w)["小美"] == new


def test_swap_in_two_people_codes_in_one_cell():
    # 互換情境：甲配到乙的性別的名、乙配到甲的……新代號不會是對方剛放出來的舊代號，文字各換各的
    w = _seed()
    t = wd.read_json(turns_mod.turns_path(w))
    t["段落"][0]["原文"] = "我是小美，旁邊坐著阿明，還有大雄。"
    wd.write_json(turns_mod.turns_path(w), t)
    pre = codefix.recheck_codes(w)
    r = codefix.recheck_codes(w, apply=True, expected=pre["清單"])
    new_by = {c["本名"]: c["新"] for c in r["清單"]}
    txt = wd.read_json(turns_mod.turns_path(w))["段落"][0]["校對稿"]
    assert txt == f"我是{new_by['小美']}，旁邊坐著{new_by['阿明']}，還有黛西。", txt
    assert [x["卡片"] for x in r["要再看"]] == ["名字:N001"], "沒有第 N001 個候選、找不到來源句：照換也要再看"


def test_text_only_code_is_not_given_to_someone_else():
    w = _seed()
    t = wd.read_json(turns_mod.turns_path(w))
    t["段落"][1]["校對稿"] = "安娜說的，露西也在，湯姆補充"   # 這些代號只留在文字裡，沒有任何存代號的格子
    t["段落"][1]["原文"] = "她說的，她也在，他補充"
    wd.write_json(turns_mod.turns_path(w), t)
    for _ in range(3):
        pre = codefix.recheck_codes(w)
        new = {c["新"] for c in pre["清單"]}
        assert new and not new & {"安娜", "露西", "湯姆"}, new
    f = [c for c in epcodes.CODE_POOL_F if c not in ("安娜", "露西", "貝拉", "黛西")]
    assert next(c["新"] for c in pre["清單"] if c["本名"] == "小美") == f[0], "挑的是名單上第一個沒用過的"


def test_manual_alias_decision_is_never_touched():
    w = _seed()
    people = {"人名": [{"id": "P1", "名字": "美美", "其他寫法": [], "是誰": "學員", "行號": [], "性別": "女"}]}
    wd.write_json(personnames.people_path(w), people)
    dec = wd.read_json(personnames.decisions_path(w))
    dec["美美"] = {"做法": "換成代號", "代號": "傑克", "同一人": None}   # 人手動選了跟小美自動配一樣的代號
    wd.write_json(personnames.decisions_path(w), dec)
    epcodes.sync(w)
    before = _bytes(w)
    pre = codefix.recheck_codes(w)
    assert all(c["本名"] != "小美" for c in pre["清單"])
    assert {k["本名"]: k["原因"] for k in pre["保留"]}["小美"] == "這個代號有人手動用了"
    r = codefix.recheck_codes(w, apply=True, expected=pre["清單"])
    after = wd.read_json(personnames.decisions_path(w))
    assert after["美美"] == dec["美美"], "人手動選的決定不動"
    assert epcodes.episode_codes(w)["小美"] == "傑克" and r["已換"] == len(pre["清單"])
    del before   # 其他人（阿明）照常換；小美、美美完全沒動


def test_apply_with_changed_plan_is_refused_and_writes_nothing():
    w = _seed()
    pre = codefix.recheck_codes(w)
    t = wd.read_json(turns_mod.turns_path(w))
    t["學員"]["學員2"]["本名"] = "阿華"
    wd.write_json(turns_mod.turns_path(w), t)
    turns_mod.set_name_code(w, "阿華", next(c["新"] for c in pre["清單"] if c["本名"] == "小美"), add_roster=False)   # 預覽後有人拿走那個代號
    before = _bytes(w)
    r = codefix.recheck_codes(w, apply=True, expected=pre["清單"])
    assert r["ok"] is False and r["變了"] is True and r["已換"] == 0 and r["備份"] is None
    assert any(c["本名"] == "小美" for c in r["清單"]) and "補性別失敗" in r
    assert _bytes(w) == before and not (w / "備份").exists(), "什麼都沒寫、沒備份"
    again = codefix.recheck_codes(w, apply=True, expected=r["清單"])   # 用最新預覽再確認就能套用
    assert again["ok"] and again["已換"] == 2
    w2 = _seed()   # 沒帶清單＝舊呼叫，照舊直接套用
    assert codefix.recheck_codes(w2, apply=True)["已換"] == 2


def test_write_failure_restores_files():
    w = _seed()
    before = _bytes(w)
    orig, n = wd.write_json, {"k": 0}

    def boom(p, d, *a, **k):
        n["k"] += 1
        if n["k"] == 2:
            raise OSError("磁碟滿了（模擬）")
        return orig(p, d, *a, **k)

    wd.write_json = boom
    try:
        try:
            codefix.recheck_codes(w, apply=True)
            raise AssertionError("應該丟例外")
        except OSError:
            pass
    finally:
        wd.write_json = orig
    assert _bytes(w) == before, "已經寫的檔要還原，不留半套"


def test_sync_failure_still_reports_swapped_with_warning():
    w = _seed()
    orig = epcodes.sync
    epcodes.sync = lambda wk: (_ for _ in ()).throw(RuntimeError("模擬"))
    try:
        r = codefix.recheck_codes(w, apply=True)
    finally:
        epcodes.sync = orig
    assert r["已換"] == 2 and "警告" in r and epcodes.episode_codes(w)["小美"] != "傑克"


def test_backup_includes_snapshot_and_people_list():
    w = _seed()
    r = codefix.recheck_codes(w, apply=True)
    b = w / r["備份"]
    assert (b / "校對" / "代號表紀錄.json").exists() and (b / "校對" / "人名清單.json").exists()
    assert (b / "校對" / "代號自動配.json").exists()


def test_preview_reports_gender_fill():
    w = _seed()
    old = personnames.fill_genders
    try:
        personnames.fill_genders = lambda workdir, **k: {"補了": 2, "不確定": 1, "失敗": False}
        r = codefix.recheck_codes(w)
        assert r["補性別失敗"] is False and r["補性別"] == {"補了": 2, "不確定": 1}
        personnames.fill_genders = lambda workdir, **k: {"補了": 0, "不確定": 0, "失敗": True}
        assert codefix.recheck_codes(w)["補性別失敗"] is True
        def boom(workdir, **k):
            raise RuntimeError("模擬")
        personnames.fill_genders = boom
        r = codefix.recheck_codes(w)
        assert r["補性別失敗"] is True and r["清單"], "補不起來照現有欄位繼續"
    finally:
        personnames.fill_genders = old


def test_server_route_expected_list():
    import json
    import threading
    import urllib.error
    import urllib.request

    from bookclub import server as srv

    w = _seed()
    httpd = srv.BookclubServer(("127.0.0.1", 0), srv.Handler, workdir=w, video=None)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def post(body):
        req = urllib.request.Request(base + "/api/codes/recheck", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    try:
        a = post({"套用": False})
        stale = [{"本名": c["本名"], "舊": c["舊"], "新": "不是這個"} for c in a["清單"]]
        b = post({"套用": True, "清單": stale})
        assert b["ok"] is False and b["變了"] is True and epcodes.episode_codes(w)["小美"] == "傑克"
        c = post({"套用": True, "清單": [{"本名": x["本名"], "舊": x["舊"], "新": x["新"]} for x in a["清單"]]})
        assert c["ok"] and c["已換"] == 2
        try:
            post({"套用": True, "清單": "壞的"})
            raise AssertionError("格式不對要回錯")
        except urllib.error.HTTPError as e:
            assert e.code == 400
    finally:
        httpd.shutdown()
        httpd.server_close()

# ---------- 第二輪審查（#326 修正單 G1） ----------

def _say(w: Path, i: int, text: str) -> None:
    """改第 i 句逐字稿（兩個檔一起），時間是 4*i 到 4*i+3.6 秒。"""
    for path in (wd.merged_transcript_path(w), wd.speakers_path(w)):
        data = wd.read_json(path)
        data["sentences"][i]["text"] = text
        wd.write_json(path, data)


def _own_source_case():
    """小美（女）自動配到「馬克」。名字卡 1（第 19 句）、重疊 R1（第 2 句）、人工整段 NM001（第 4 句）各有兩份：
    來源句乾淨的要換；來源句本來就有「馬克杯」的（卡 2、R2、NM002）不換、標要再看。全部虛構。"""
    root = Path(tempfile.mkdtemp()) / "base"
    fake_workdir.make(root)
    w = root / "工作區"
    tp = turns_mod.turns_path(w)
    t = wd.read_json(tp)
    t["學員"]["學員1"]["本名"], t["本名代號"], t["學員"]["學員1"]["代號"] = "小美", {"小美": "馬克"}, "馬克"
    wd.write_json(tp, t)
    _say(w, 2, "請小美再說一次。")
    _say(w, 3, "桌上有個馬克杯。")
    _say(w, 4, "小美剛剛講完了。")
    _say(w, 5, "我的馬克杯呢。")
    _say(w, 30, "阿明拿著馬克杯。")
    wd.write_json(epcodes.auto_path(w), {"自動配": {"小美": "馬克"}, "依據": {"小美": "名冊"}})
    wd.write_json(review.name_decisions_path(w), {"1": {"改稿": "剛剛馬克分享得很好。", "已確認": True},
                                                  "2": {"改稿": "請馬克放下馬克杯。", "已確認": True}})
    manual = [{"id": i, "start": a, "end": a + 3.6, "整段文字": x, "代號": "馬克", "matched_text": "小美", "老師整段": True}
              for i, a, x in (("NM001", 16.0, "馬克剛剛講完了。"), ("NM002", 20.0, "馬克的馬克杯呢。"))]
    wd.write_json(review.review_path(w), {
        "重疊": {"R1": {"老師文字": "請馬克再說一次。", "做法": "只留老師", "已確認": True},
               "R2": {"老師文字": "馬克，桌上有個杯子。", "做法": "只留老師", "已確認": True}},
        "人工重疊": [{"id": "R1", "start": 8.5, "end": 9.5}, {"id": "R2", "start": 12.5, "end": 13.5}],
        "人工名字": manual})
    epcodes.sync(w)
    return w


def test_each_cell_uses_its_own_source_sentence():
    w = _own_source_case()
    pre = codefix.recheck_codes(w)
    c = pre["清單"][0]
    assert c["部分格子不換"] and c["不換格數"] == 3 and c["要再看格數"] == 3, c
    r = codefix.recheck_codes(w, apply=True, expected=pre["清單"])
    new = c["新"]
    nd = wd.read_json(review.name_decisions_path(w))
    rv = wd.read_json(review.review_path(w))
    manual = {m["id"]: m["整段文字"] for m in rv["人工名字"]}
    # 別的句子有「馬克杯」不影響這幾格：沒有同一個人兩個代號
    assert nd["1"]["改稿"] == f"剛剛{new}分享得很好。" and nd["1"]["已確認"] is True and "代號改過" not in nd["1"]
    assert rv["重疊"]["R1"]["老師文字"] == f"請{new}再說一次。" and rv["重疊"]["R1"]["已確認"] is True
    assert manual["NM001"] == f"{new}剛剛講完了。"
    # 自己的來源句有「馬克杯」的整格不換、標要再看（寫在檔案裡）
    assert nd["2"]["改稿"] == "請馬克放下馬克杯。" and rv["重疊"]["R2"]["老師文字"] == "馬克，桌上有個杯子。"
    assert manual["NM002"] == "馬克的馬克杯呢。"
    for box in (nd["2"], nd["NM002"], rv["重疊"]["R2"]):
        assert box["代號改過"] == "馬克", box   # 名字卡只寫標記；畫面算不算確認看下面的 page_data
    assert {x["卡片"] for x in r["要再看"]} == {"名字:2", "名字:NM002", "重疊:R2"}, r["要再看"]
    # 第 3 步畫面讀得到：這幾張卡回到還沒確認
    items = {(x["類型"], x["id"]): x for x in review.page_data(w)["項目"]}
    assert items[("名字", "2")]["已確認"] is False and items[("重疊", "R2")]["已確認"] is False
    assert items[("名字", "NM002")]["已確認"] is False and items[("重疊", "R1")]["已確認"] is True


def test_missing_source_swaps_and_marks():
    w = _own_source_case()
    wd.write_json(review.name_decisions_path(w), {"99": {"改稿": "請馬克說。", "已確認": True}})   # 沒有第 99 個候選
    pre = codefix.recheck_codes(w)
    r = codefix.recheck_codes(w, apply=True, expected=pre["清單"])
    d = wd.read_json(review.name_decisions_path(w))["99"]
    assert d["改稿"] == f"請{pre['清單'][0]['新']}說。" and d["代號改過"] == "馬克"
    assert "名字:99" in {x["卡片"] for x in r["要再看"]}


def test_marked_cards_carry_flag_until_person_confirms():
    # 名字卡、重疊卡帶出 `代號改過`；全部照建議確認不按它們；人確認後拿掉
    w = _own_source_case()
    pre = codefix.recheck_codes(w)
    codefix.recheck_codes(w, apply=True, expected=pre["清單"])
    marked = (("名字", "2"), ("名字", "NM002"), ("重疊", "R2"))

    def items():
        return {(x["類型"], x["id"]): x for x in review.page_data(w)["項目"]}

    for k in marked:
        it = items()[k]
        assert it["代號改過"] == "馬克" and it["已確認"] is False, it
        assert review.bulk_skip_reason(it, set(), []) in ("代號改過", "人工新增"), it
    assert "代號改過" not in items()[("重疊", "R1")]
    review.pass_all(w)
    assert all(items()[k]["已確認"] is False and items()[k]["代號改過"] == "馬克" for k in marked)
    # 只是改備註不算看過
    review.save_overlap(w, "R2", {"備註": "等等看"})
    assert items()[("重疊", "R2")]["代號改過"] == "馬克"
    review.save_overlap(w, "R2", {"已確認": True})
    review.save_name(w, "2", {"改稿": "請安娜放下馬克杯。", "已確認": True})
    assert "代號改過" not in wd.read_json(review.review_path(w))["重疊"]["R2"]
    assert "代號改過" not in wd.read_json(review.name_decisions_path(w))["2"]
    for k in (("名字", "2"), ("重疊", "R2")):
        assert "代號改過" not in items()[k] and items()[k]["已確認"] is True, items()[k]


def test_word_typed_by_hand_is_not_swapped():
    # 逐字稿聽成「馬可思」，校對時改成「馬克思」：格子裡的「馬克」比原文提到小美的次數多 → 整格不換、標要再看
    w = _own_source_case()
    tp = turns_mod.turns_path(w)
    t = wd.read_json(tp)
    t["段落"][0].update({"說話者": "學員1", "原文": "我是小美，今天想談馬可思。", "校對稿": "我是馬克，今天想談馬克思。", "已確認": True})
    wd.write_json(tp, t)
    rv = wd.read_json(review.review_path(w))
    rv["人工名字"][0]["整段文字"] = "請馬克說說馬克思主義。"
    wd.write_json(review.review_path(w), rv)
    pre = codefix.recheck_codes(w)
    assert any("【馬克】思" in x for x in pre["清單"][0]["不換的上下文"]), pre["清單"][0]
    codefix.recheck_codes(w, apply=True, expected=pre["清單"])
    seg = wd.read_json(tp)["段落"][0]
    assert seg["校對稿"] == "我是馬克，今天想談馬克思。" and seg["已確認"] is False and seg["代號改過"] == "馬克"
    assert wd.read_json(review.review_path(w))["人工名字"][0]["整段文字"] == "請馬克說說馬克思主義。"
    assert wd.read_json(review.name_decisions_path(w))["NM001"]["代號改過"] == "馬克"


def test_preview_does_not_block_other_step3_writes():
    import json
    import threading
    import urllib.error
    import urllib.request

    from bookclub import server as srv

    w = _seed()
    httpd = srv.BookclubServer(("127.0.0.1", 0), srv.Handler, workdir=w, video=None)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def post(path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())

    asking, release = threading.Event(), threading.Event()
    old = personnames.fill_genders

    def slow(workdir, **k):
        asking.set()
        release.wait(20)
        return {"補了": 0, "不確定": 0, "失敗": False}

    personnames.fill_genders = slow
    got = {}
    try:
        t = threading.Thread(target=lambda: got.update(post("/api/codes/recheck", {"套用": False})))
        t.start()
        assert asking.wait(10)
        post("/api/review/overlap", {"id": "R9", "備註": "預覽還在問的時候存的"})   # 被鎖住會逾時
        assert t.is_alive(), "預覽還沒回來，另一個存檔就做完了"
        release.set()
        t.join(10)
        assert len(got["清單"]) == 2
        calls = []
        personnames.fill_genders = lambda workdir, **k: calls.append(1)
        assert post("/api/codes/recheck", {"套用": True, "清單": got["清單"]})["已換"] == 2
        assert calls == [], "套用帶預覽清單：不在寫入鎖裡再問一次"
        try:
            post("/api/codes/recheck", {"套用": True, "清單": "壞的"})
            raise AssertionError("格式不對要回錯")
        except urllib.error.HTTPError as e:
            assert e.code == 400 and json.loads(e.read())["意外"] is True
    finally:
        release.set()
        personnames.fill_genders = old
        httpd.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for fn in tests:
        fn()
        print(f"✓ {fn.__name__}")
    print(f"{len(tests)}/{len(tests)} 通過")
