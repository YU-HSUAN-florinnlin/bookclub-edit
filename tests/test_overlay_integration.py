"""名冊補充檔（#332）疊加後，跟「這一集的代號」那一串（epcodes、personnames、students、交接快照）一起跑的整合測試。

單元層的規則（對照、性別、設定包）在 test_roster_overlay.py；這裡只看疊加後各處有沒有對得起來：
R4 審查找到的幾個情境——「是上面的學員」疊加後丟代號、兩個代號併成一人、快照漏帶正確名字、
正確名字是別人的其他寫法、同一個名冊外的人拿到不同性別、名冊外的人當「同一人」。
全部合成資料（自編名字）、暫存資料夾，不碰 ~/讀書會剪輯資料、不跑模型。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_overlay_integration.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from bookclub import epcodes, handoff, names, personnames, students  # noqa: E402

ROSTER = ("中文名,其他寫法,英文代號,聲線,性別\n"
          "甲甲,,,,\n"
          "乙乙,,,,\n"
          "丁丁,丙丙,,,\n"
          "己己,,,,女\n")


class _Data:
    """暫時把老師資料夾指到 d 底下（名冊、補充檔都在這裡）。"""

    def __init__(self, roster: str = ROSTER, overlay: str | None = None):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "名冊.csv").write_text(roster, encoding="utf-8")
        (self.d / "敏感詞.csv").write_text("原詞,替代詞\n", encoding="utf-8")
        (self.d / "發音對照表.csv").write_text("原字,生成用,原因,建立日期\n", encoding="utf-8")
        if overlay is not None:
            self.set_overlay(overlay)

    def set_overlay(self, text: str) -> None:
        (self.d / names.OVERLAY_FILE).write_text(text, encoding="utf-8")

    def __enter__(self):
        self.old = os.environ.get("BOOKCLUB_DATA_DIR")
        os.environ["BOOKCLUB_DATA_DIR"] = str(self.d)
        return self

    def __exit__(self, *a):
        if self.old is None:
            os.environ.pop("BOOKCLUB_DATA_DIR", None)
        else:
            os.environ["BOOKCLUB_DATA_DIR"] = self.old


def _workdir(codes: dict | None = None, people: list | None = None, decisions: dict | None = None,
             turns: list | None = None) -> Path:
    w = Path(tempfile.mkdtemp()) / "ws"
    (w / "校對").mkdir(parents=True)
    (w / "校對" / "段落.json").write_text(json.dumps(
        {"本名代號": codes or {}, "學員": {}, "段落": turns or []}, ensure_ascii=False), encoding="utf-8")
    (w / "校對" / "人名清單.json").write_text(json.dumps(
        {"人名": [{"名字": n, "其他寫法": []} for n in (people or [])]}, ensure_ascii=False), encoding="utf-8")
    (w / "校對" / "人名決定.json").write_text(json.dumps(decisions or {}, ensure_ascii=False), encoding="utf-8")
    return w


def _table(w: Path, *spell: str) -> dict:
    return {r["寫法"]: r.get("代號") or "" for r in epcodes.replace_table(w) if r["寫法"] in spell}


# ---------- epcodes：同一人、代號查表要過疊加後的本名 ----------

def test_same_person_keeps_code_after_both_merged_to_name_outside_roster():
    # 丁（名冊上的甲甲）③ 選「是上面的學員 乙乙」，乙乙在 ② 選了 Bob；補充檔把兩人都併到名冊外的丙丙真名
    d = _Data()
    w = _workdir(codes={"乙乙": "Bob"}, people=["甲甲"], decisions={"甲甲": {"做法": "是上面的學員", "同一人": "乙乙"}})
    with d:
        assert _table(w, "甲甲", "乙乙") == {"甲甲": "Bob", "乙乙": "Bob"}
        d.set_overlay("寫法,正確名字,性別\n甲甲,陳真名,\n乙乙,陳真名,\n")
        assert epcodes.episode_codes(w) == {"陳真名": "Bob", "乙乙": "Bob"}, "② 存的舊本名也查得到同一個代號"
        t = _table(w, "甲甲", "乙乙", "陳真名")
        assert t == {"甲甲": "Bob", "乙乙": "Bob", "陳真名": "Bob"}, "不能掉成空代號（空代號＝照原聲念出）"


def test_same_person_target_renamed_by_overlay_keeps_alias_code():
    # 「名冊沒有、轉錯字」的寫法 ③ 選「是上面的學員 甲甲」，甲甲有 Ann；補充檔後來把甲甲併到乙乙
    d = _Data()
    w = _workdir(codes={"甲甲": "Ann"}, people=["戊戊"], decisions={"戊戊": {"做法": "是上面的學員", "同一人": "甲甲"}})
    with d:
        assert epcodes.episode_codes(w).get("戊戊") == "Ann"
        d.set_overlay("寫法,正確名字,性別\n甲甲,乙乙,\n")
        c = epcodes.episode_codes(w)
        assert c.get("戊戊") == "Ann" and c.get("乙乙") == "Ann"
        assert _table(w, "甲甲") == {"甲甲": "Ann"}


def test_roster_spelling_decided_same_person_gets_overlay_target_code():
    # 名冊上的丙丙（丁丁的其他寫法）這一集 ③ 選「是上面的學員 甲甲」；甲甲有 Ann，補充檔把甲甲併到乙乙
    d = _Data()
    w = _workdir(codes={"甲甲": "Ann"}, people=["丙丙"], decisions={"丙丙": {"做法": "是上面的學員", "同一人": "甲甲"}})
    with d:
        d.set_overlay("寫法,正確名字,性別\n甲甲,乙乙,\n")
        spell = epcodes.episode_spellings(w)
        assert spell["丙丙"][0] == "乙乙", "這一集算誰：併過去的那個人，不是已經沒人用的舊本名"
        assert _table(w, "丙丙")["丙丙"] == "Ann"


def _students_turns(w: Path, real: str) -> None:
    t = json.loads((w / "校對" / "段落.json").read_text(encoding="utf-8"))
    t["學員"] = {"學員 1": {"本名": real}, "學員 2": {}}
    (w / "校對" / "段落.json").write_text(json.dumps(t, ensure_ascii=False), encoding="utf-8")


def _prep_students(w: Path) -> list[str]:
    from bookclub import review

    t = json.loads((w / "校對" / "段落.json").read_text(encoding="utf-8"))
    dec = {"刪除建議": {}, "開始前確認": {}, "學員聲音": {"學員 1": 1, "學員 2": 1}}
    return review.prep_pending(dec, t["學員"], [], [], epcodes.episode_codes(w)).get("學員", [])


def test_old_real_name_merged_by_overlay_keeps_code_everywhere():
    # 舊集數 ② 存的本名是甲甲（代號 Ann），補充檔後來把甲甲併到乙乙：甲甲這個名字還是查得到 Ann，
    # 開始前確認不會冒出「還沒選代號」、auto_for_student 不會另配新代號蓋掉原代號
    d = _Data()
    w = _workdir(codes={"甲甲": "Ann"})
    _students_turns(w, "甲甲")
    with d:
        before = _prep_students(w)
        d.set_overlay("寫法,正確名字,性別\n甲甲,乙乙,\n")
        c = epcodes.episode_codes(w)
        assert c["甲甲"] == "Ann" and c["乙乙"] == "Ann"
        assert _prep_students(w) == before == ["學員 2 還沒選本名"], "沒有「還沒選代號」"
        assert epcodes.auto_for_student(w, "甲甲") is None
        assert json.loads((w / "校對" / "段落.json").read_text(encoding="utf-8"))["本名代號"] == {"甲甲": "Ann"}
        assert epcodes.duplicates(w, {"甲甲"}) == {}
        # 畫面用的「這一集代號」（review.js codeOf 查它）也有甲甲
        assert epcodes.code_groups(w)["這一集用到的其他代號"] == ["Ann"] or "Ann" in epcodes.code_groups(w)["女"]


def test_old_real_name_merged_when_code_comes_from_roster_row():
    # ② 沒存本名代號，代號是名冊那一列帶的（甲甲 Ann）；補充檔把甲甲併到乙乙
    d = _Data(roster=ROSTER.replace("甲甲,,,,", "甲甲,,Ann,,"))
    w = _workdir()
    _students_turns(w, "甲甲")
    with d:
        assert epcodes.episode_codes(w).get("甲甲") == "Ann"
        d.set_overlay("寫法,正確名字,性別\n甲甲,乙乙,\n")
        c = epcodes.episode_codes(w)
        assert c.get("甲甲") == "Ann" and c.get("乙乙") == "Ann"
        assert _prep_students(w) == ["學員 2 還沒選本名"]
        assert epcodes.auto_for_student(w, "甲甲") is None


def test_same_person_alias_target_falls_back_to_merged_person_only_with_overlay():
    # 同一人那位是別人的其他寫法（乙已）：沒補充檔時查不到代號（跟 main 一樣）；有補充檔把本名併走才改看併過去的人
    d = _Data(roster=_R_NEW)
    w = _workdir(codes={"丙丙": "Cat"}, people=["庚庚"], decisions={"庚庚": {"做法": "是上面的學員", "同一人": "丙丙"}})
    with d:
        assert epcodes.episode_codes(w).get("庚庚") == "Cat"
        d.set_overlay("寫法,正確名字,性別\n丙丙,乙乙,\n")
        c = epcodes.episode_codes(w)
        assert c.get("庚庚") == "Cat" and c.get("乙乙") == "Cat"


# ---------- propagate：兩個本名併成一人 ----------

def test_propagate_merged_two_codes_marks_review_not_swapped():
    turns = [{"id": "t1", "校對稿": "謝謝 Ann 和 Bob 的分享", "已確認": True},
             {"id": "t2", "校對稿": "這段沒有代號", "已確認": True}]
    d = _Data()
    w = _workdir(codes={"甲甲": "Ann", "乙乙": "Bob"}, turns=turns)
    with d:
        epcodes.propagate(w)   # 第一次：只記下代號表
        d.set_overlay("寫法,正確名字,性別\n甲甲,陳真名,\n乙乙,陳真名,\n")
        r = epcodes.propagate(w)
    t = {x["id"]: x for x in json.loads((w / "校對" / "段落.json").read_text(encoding="utf-8"))["段落"]}
    assert r["換"] == {} and r["要再看"] == ["t1"]
    assert t["t1"]["已確認"] is False and "Ann" in t["t1"]["校對稿"] and "Bob" in t["t1"]["校對稿"], "不自動換成別人的代號"
    assert t["t2"]["已確認"] is True


def test_propagate_merged_same_code_and_renamed_person_still_swap():
    turns = [{"id": "t1", "校對稿": "Ann 說", "已確認": True}]
    d = _Data()
    w = _workdir(codes={"甲甲": "Ann"}, turns=turns)
    with d:
        epcodes.propagate(w)
        d.set_overlay("寫法,正確名字,性別\n甲甲,乙乙,\n")   # 只是改名、沒有兩個代號：代號沒變，不動文字
        r = epcodes.propagate(w)
        assert r["換"] == {} and r["要再看"] == []
        assert epcodes.episode_codes(w) == {"乙乙": "Ann", "甲甲": "Ann"}


# ---------- personnames：mentioned、decide ----------

def test_mentioned_same_person_shows_code_of_merged_person():
    d = _Data()
    w = _workdir(codes={"乙乙": "Bob"}, people=["戊戊"], decisions={"戊戊": {"做法": "是上面的學員", "同一人": "乙乙"}})
    (w / "校對" / "人名清單.json").write_text(json.dumps({"人名": [
        {"id": "P1", "名字": "戊戊", "其他寫法": [], "是誰": "學員", "說明": "", "句子": [], "次數": 1, "老師說": 1, "學員說": 0, "第一次": 0.0}]},
        ensure_ascii=False), encoding="utf-8")
    with d:
        d.set_overlay("寫法,正確名字,性別\n乙乙,甲甲,\n")
        row = next(x for x in personnames.mentioned(w) if x["名字"] == "戊戊")
        assert row["代號"] == "Bob" and row["同一人"] == "甲甲", "畫面選單對得回疊加後的本名"
        saved = json.loads((w / "校對" / "人名決定.json").read_text(encoding="utf-8"))
        assert saved["戊戊"]["同一人"] == "乙乙", "存檔的決定不改"


def _people_file(w: Path, name: str) -> None:
    (w / "校對" / "人名清單.json").write_text(json.dumps({"人名": [
        {"id": "P1", "名字": name, "其他寫法": [], "是誰": "學員", "說明": "", "句子": [], "次數": 1, "老師說": 1, "學員說": 0, "第一次": 0.0}]},
        ensure_ascii=False), encoding="utf-8")


def test_decide_same_person_pointing_outside_roster_adds_spelling_to_merged_row():
    # 補充檔把甲甲併到名冊外的陳真名；③ 把新寫法「阿強」選成「是上面的學員 陳真名」→ 補進併過去的那一列（甲甲）的其他寫法，
    # 別支影片（沒有這條決定）也把阿強算成陳真名，不會變成名冊上獨立的另一個人
    d = _Data(overlay="寫法,正確名字,性別\n甲甲,陳真名,\n")
    w = _workdir(codes={"甲甲": "Ann"}, people=["阿強"])
    _people_file(w, "阿強")
    with d, mock.patch.object(personnames, "request_rescan"):
        before = (d.d / "名冊.csv").read_text(encoding="utf-8").count("\n")
        res = personnames.decide(w, "阿強", "是上面的學員", same_as="陳真名")
        assert res["加進名冊"] is False, "不新增獨立的一列"
        text = (d.d / "名冊.csv").read_text(encoding="utf-8")
        assert text.count("\n") == before and "阿強" in next(l for l in text.splitlines() if l.startswith("甲甲"))
        assert epcodes.roster_canon(names.load_roster(d.d / "名冊.csv"))["阿強"] == "陳真名"
        assert epcodes.episode_codes(w).get("陳真名") == "Ann" and _table(w, "阿強") == {"阿強": "Ann"}
        w2 = _workdir(codes={"甲甲": "Ann"})   # 別支影片：沒有這條決定
        assert _table(w2, "阿強") == {"阿強": "Ann"}
        # 同一個人再選一次別的寫法：也走同一列，不重複記
        assert personnames.add_roster_alias("甲甲", ["阿強"]) == []


def test_decide_same_person_not_on_roster_at_all_still_adds_new_row():
    # 沒有任何名冊列併到這位（② 選的名字名冊裡沒有）→ 照舊新增
    d = _Data()
    w = _workdir(codes={"路人乙": "Ann"}, people=["阿強"])
    _people_file(w, "阿強")
    with d, mock.patch.object(personnames, "request_rescan"):
        res = personnames.decide(w, "阿強", "是上面的學員", same_as="路人乙")
        assert res["加進名冊"] is True
        assert any(r["寫法"] == "阿強" for r in names.load_roster(d.d / "名冊.csv"))


def test_decide_same_person_on_roster_row_still_adds_alias():
    d = _Data()
    w = _workdir(codes={"甲甲": "Ann"}, people=["阿強"])
    with d, mock.patch.object(personnames, "request_rescan"):
        res = personnames.decide(w, "阿強", "是上面的學員", same_as="甲甲")
        assert res["加進名冊"] is False
        assert "阿強" in next(l for l in (d.d / "名冊.csv").read_text(encoding="utf-8").splitlines() if l.startswith("甲甲"))


# ---------- students、補充檔邊界規則 ----------

def test_roster_gender_for_person_outside_roster_and_same_name_rows():
    d = _Data(overlay="寫法,正確名字,性別\n甲甲,陳真名,女\n乙乙,陳真名,女\n")
    with d:
        assert students.roster_gender("陳真名") == "女" and students.roster_gender("甲甲") == "女"
        d.set_overlay("寫法,正確名字,性別\n甲甲,陳真名,女\n乙乙,陳真名,男\n")   # 同一個人底下兩列說法不同＝都當沒填
        assert students.roster_gender("陳真名") is None
        assert students.roster_gender("甲甲") is None and students.roster_gender("乙乙") is None
        assert students.roster_gender("己己") == "女", "名冊自己有填的不受影響"


def test_target_is_other_spelling_consistent_in_codes():
    # 正確名字寫「丙丙」（丁丁的其他寫法）→ 甲甲改指向丁丁；甲甲、丙丙、丁丁同一人同一個代號
    d = _Data(overlay="寫法,正確名字,性別\n甲甲,丙丙,\n")
    w = _workdir(codes={"丁丁": "Dan"})
    with d:
        c = names.load_roster(d.d / "名冊.csv")
        assert {r["寫法"]: r["canonical"] for r in c}["甲甲"] == "丁丁" == {r["寫法"]: r["canonical"] for r in c}["丙丙"]
        assert _table(w, "甲甲", "丙丙", "丁丁") == {"甲甲": "Dan", "丙丙": "Dan", "丁丁": "Dan"}
        assert names.overlay_report(d.d / "名冊.csv")["忽略原因"] == {names.ALIAS_REDIRECT: 1}


# ---------- 交接快照來回 ----------

def test_snapshot_round_trip_when_only_correct_name_appears():
    d = _Data(overlay="寫法,正確名字,性別\n乙乙,陳真名,女\n")
    w = _workdir(turns=[{"id": "t1", "校對稿": "陳真名說她今天很開心"}])
    with d:
        snap = handoff.build_snapshot(w)
        assert "乙乙" in snap["名冊補充.csv"].decode("utf-8-sig") and "乙乙" in snap["名冊.csv"].decode("utf-8-sig")
        sd = handoff.snapshot_dir(w)
        sd.mkdir(parents=True)
        for n, b in snap.items():
            (sd / n).write_bytes(b)
    with _Data(roster="中文名,其他寫法,英文代號,聲線,性別\n"):   # 夥伴那台：本機名冊是空的，只靠快照
        rows = names.load_roster(handoff.setting_path(w, "名冊.csv"))
        assert any(r["寫法"] == "陳真名" for r in rows) and {r["寫法"]: r["canonical"] for r in rows}["乙乙"] == "陳真名"
        assert students.roster_gender("陳真名", w) == "女"


def test_snapshot_chain_target_in_roster_only_final_name_in_text():
    d = _Data(overlay="寫法,正確名字,性別\n甲甲,乙乙,\n乙乙,陳真名,\n")
    w = _workdir(turns=[{"id": "t1", "校對稿": "陳真名來了"}])
    with d:
        snap = handoff.build_snapshot(w)
        ov = snap["名冊補充.csv"].decode("utf-8-sig")
        assert "甲甲" in ov and "乙乙" in ov, "鏈上的列一起帶"
        assert "己己" not in snap["名冊.csv"].decode("utf-8-sig")


# ---------- 沒補充檔＝跟以前完全一樣（預期值是在 main 上跑出來寫死的，不是拿自己比自己） ----------

_R_OLD = "中文名,其他寫法,英文代號,聲線,性別\n甲甲,甲假、甲夾,Ann,,女\n乙乙,乙已,Bob,,男生\n丙丙,,,,\n丁丁,丙炳,,,\n"
_R_NEW = "中文名,其他寫法,聲線,性別\n甲甲,甲假,,女\n乙乙,乙已,,\n丙丙,,,\n丁丁,丙炳/乙已,,\n"
_NO_OVERLAY_CASES = {
    "s1_舊名冊有代號欄": (_R_OLD, {"丙丙": "Cat"},
        [("甲夾", ["甲家"]), ("戊戊", []), ("乙已", [])],
        {"甲夾": {"做法": "是上面的學員", "同一人": "丙丙"}, "戊戊": {"做法": "換成代號", "代號": "Eve", "決定時名冊對到": {"戊戊": ""}},
         "乙已": {"做法": "不用處理", "決定時名冊對到": {"乙已": "乙乙"}}},
        {"codes": {"丙丙": "Cat", "乙乙": "Bob", "戊戊": "Eve", "甲夾": "Cat", "甲甲": "Ann"},
         "table": [("丁丁", "丁丁", ""), ("丙丙", "丙丙", "Cat"), ("丙炳", "丁丁", ""), ("乙乙", "乙乙", "Bob"), ("乙已", "乙乙", "Bob"),
                   ("甲假", "甲甲", "Ann"), ("甲夾", "丙丙", "Cat"), ("甲甲", "甲甲", "Ann")],
         "spell": {"甲夾": ("丙丙", "是上面的學員", "甲甲")},
         "names": {"丁丁": "丁丁", "丙丙": "丙丙", "丙炳": "丁丁", "乙乙": "乙乙", "乙已": "乙乙", "戊戊": "戊戊", "甲假": "甲甲",
                   "甲夾": "甲甲", "甲家": "甲甲", "甲甲": "甲甲"}}),
    "s2_新名冊": (_R_NEW, {"甲甲": "Ann", "乙乙": "Bob"},
        [("丙炳", []), ("乙已", []), ("己己", ["己幾"])],
        {"丙炳": {"做法": "是上面的學員", "同一人": "甲甲"}, "乙已": {"做法": "換成代號", "代號": "Zed", "決定時名冊對到": {"乙已": "乙乙"}},
         "己己": {"做法": "不是名字"}},
        {"codes": {"丙炳": "Ann", "乙乙": "Bob", "乙已": "Zed", "甲甲": "Ann"},
         "table": [("丁丁", "丁丁", ""), ("丙丙", "丙丙", ""), ("丙炳", "甲甲", "Ann"), ("乙乙", "乙乙", "Bob"), ("乙已", "乙已", "Zed"),
                   ("乙已", "乙已", "Zed"), ("甲假", "甲甲", "Ann"), ("甲甲", "甲甲", "Ann")],
         "spell": {"丙炳": ("甲甲", "是上面的學員", "丁丁"), "乙已": ("乙已", "換成代號", "丁丁")},
         "names": {"丁丁": "丁丁", "丙丙": "丙丙", "丙炳": "丁丁", "乙乙": "乙乙", "乙已": "乙乙", "己己": "己己", "己幾": "己己",
                   "甲假": "甲甲", "甲甲": "甲甲"}}),
    "s3_同一人是別人的其他寫法": (_R_NEW, {"乙乙": "Bob", "丁丁": "Dan"},
        [("庚庚", [])],
        {"庚庚": {"做法": "是上面的學員", "同一人": "乙已"}},   # 乙已 不是任何人的本名：沒補充檔時查不到代號，庚庚就沒有代號（main 的行為）
        {"codes": {"丁丁": "Dan", "乙乙": "Bob"},
         "table": [("丁丁", "丁丁", "Dan"), ("丙丙", "丙丙", ""), ("丙炳", "丁丁", "Dan"), ("乙乙", "乙乙", "Bob"), ("乙已", "丁丁", "Dan"),
                   ("乙已", "乙乙", "Bob"), ("甲假", "甲甲", ""), ("甲甲", "甲甲", "")],
         "spell": {},
         "names": {"丁丁": "丁丁", "丙丙": "丙丙", "丙炳": "丁丁", "乙乙": "乙乙", "乙已": "乙乙", "庚庚": "庚庚", "甲假": "甲甲", "甲甲": "甲甲"}}),
    "s4_同一人是這一集自己決定的寫法": (_R_NEW, {"乙乙": "Bob"},
        [("丙炳", []), ("庚庚", [])],
        {"丙炳": {"做法": "換成代號", "代號": "Kim", "決定時名冊對到": {"丙炳": ""}}, "庚庚": {"做法": "是上面的學員", "同一人": "丙炳"}},
        {"codes": {"丙炳": "Kim", "乙乙": "Bob", "庚庚": "Kim"},
         "table": [("丁丁", "丁丁", ""), ("丙丙", "丙丙", ""), ("丙炳", "丙炳", "Kim"), ("乙乙", "乙乙", "Bob"), ("乙已", "丁丁", ""),
                   ("乙已", "乙乙", "Bob"), ("甲假", "甲甲", ""), ("甲甲", "甲甲", "")],
         "spell": {"丙炳": ("丙炳", "換成代號", "丁丁")},
         "names": {"丁丁": "丁丁", "丙丙": "丙丙", "丙炳": "丁丁", "乙乙": "乙乙", "乙已": "乙乙", "庚庚": "庚庚", "甲假": "甲甲", "甲甲": "甲甲"}}),
    "s5_改回不用處理": (_R_NEW, {"甲甲": "Ann"},
        [("甲假", [])],
        {"甲假": {"做法": "不用處理", "改回前是同一人": "甲甲", "決定時名冊對到": {"甲假": "甲甲"}}},
        {"codes": {"甲甲": "Ann"},
         "table": [("丁丁", "丁丁", ""), ("丙丙", "丙丙", ""), ("丙炳", "丁丁", ""), ("乙乙", "乙乙", ""), ("乙已", "丁丁", ""),
                   ("乙已", "乙乙", ""), ("甲甲", "甲甲", "Ann")],
         "spell": {"甲假": ("甲假", "不用處理", "甲甲")},
         "names": {"丁丁": "丁丁", "丙丙": "丙丙", "丙炳": "丁丁", "乙乙": "乙乙", "乙已": "乙乙", "甲假": "甲甲", "甲甲": "甲甲"}}),
}


def test_no_overlay_outputs_match_main_fixed_values():
    # 沒有補充檔時，episode_codes／replace_table／episode_spellings／name_spellings 要跟 main 逐項一致
    for tag, (roster, codes, people, dec, want) in _NO_OVERLAY_CASES.items():
        d = _Data(roster=roster)
        w = _workdir(codes=codes, decisions=dec)
        (w / "校對" / "人名清單.json").write_text(json.dumps(
            {"人名": [{"名字": n, "其他寫法": a} for n, a in people]}, ensure_ascii=False), encoding="utf-8")
        with d:
            assert epcodes.episode_codes(w) == want["codes"], tag
            assert sorted((r["寫法"], r["canonical"], r.get("代號") or "") for r in epcodes.replace_table(w)) == sorted(want["table"]), tag
            assert {a: tuple(b) for a, b in epcodes.episode_spellings(w).items()} == want["spell"], tag
            assert dict(sorted(epcodes.name_spellings(w).items())) == dict(sorted(want["names"].items())), tag


def test_no_overlay_everything_same():
    d = _Data()
    w = _workdir(codes={"乙乙": "Bob"}, people=["甲甲"], decisions={"甲甲": {"做法": "是上面的學員", "同一人": "乙乙"}})
    with d:
        assert epcodes.episode_codes(w) == {"乙乙": "Bob", "甲甲": "Bob"}   # 固定值（main 的結果）
        assert names.load_roster(d.d / "名冊.csv") == names.load_roster(d.d / "名冊.csv", overlay=False)


def test_overlay_remap_empty_without_overlay():
    d = _Data()
    with d:
        assert epcodes.overlay_remap(names.load_roster(d.d / "名冊.csv")) == {}
        d.set_overlay("寫法,正確名字,性別\n甲甲,陳真名,\n")
        assert epcodes.overlay_remap(names.load_roster(d.d / "名冊.csv")) == {"甲甲": "陳真名"}


def test_alias_not_added_when_it_is_another_rows_name_merged_away():
    """R6：甲甲 被補充檔併到 乙乙 後，不能再被寫進 丁丁 那一列的其他寫法（名冊檔永久寫入，拿掉補充檔也回不來）。"""
    with _Data(overlay="寫法,正確名字,性別\n甲甲,乙乙,\n") as d:
        assert personnames.add_roster_alias("丁丁", ["甲甲"]) == []
        assert (d.d / "名冊.csv").read_text(encoding="utf-8") == ROSTER


def test_duplicates_ignores_old_name_of_same_merged_person():
    """R6：舊本名與併過去的人共用代號是同一人，不算「同一集有人用了同一個代號」；真的兩個人共用照樣報。"""
    with _Data(overlay="寫法,正確名字,性別\n甲甲,乙乙,\n"):
        w = _workdir(codes={"甲甲": "Ann"})
        assert epcodes.duplicates(w, only={"甲甲", "乙乙"}) == {}
        w = _workdir(codes={"甲甲": "Ann", "己己": "Ann"})
        assert epcodes.duplicates(w, only={"甲甲", "己己"}) == {"Ann": ["乙乙", "己己"]}


def _run_all() -> int:
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, func in tests:
        try:
            func()
            print(f"✓ {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            import traceback

            traceback.print_exc()
            print(f"✗ {name}：{exc!r}")
    print(f"{len(tests) - failed}/{len(tests)} 通過")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_run_all())
