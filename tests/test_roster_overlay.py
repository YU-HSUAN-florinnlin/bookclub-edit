"""名冊補充檔（#332）：`名冊補充.csv`（寫法,正確名字,性別）疊在名冊上，不改名冊原檔。

全部合成資料（自編的名字）、暫存資料夾，不碰 ~/讀書會剪輯資料、不跑模型。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_roster_overlay.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401

import os
import sys
import tempfile
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from bookclub import handoff, names, profile, students  # noqa: E402

# 王甲 與 王佳（語音辨識轉錯）其實是同一人；李乙、李一 是同一人；趙丙 名冊沒填性別、孫丁 名冊填了女
ROSTER = ("中文名,其他寫法,英文代號,聲線,性別\n"
          "王甲,小甲,Ann,,\n"
          "王佳,,Bob,,\n"
          "李乙,,Cat,,男\n"
          "李一,,Dan,,\n"
          "趙丙,,Eve,,\n"
          "孫丁,,Fay,,女\n")
EMPTY_ROSTER = "中文名,其他寫法,英文代號,聲線,性別\n"
EMPTY_OVERLAY = {"對照": {}, "性別": {}, "忽略": []}


def _dir(roster: str | None = ROSTER, overlay: str | None = None) -> Path:
    d = Path(tempfile.mkdtemp())
    if roster is not None:
        (d / "名冊.csv").write_text(roster, encoding="utf-8")
    if overlay is not None:
        (d / names.OVERLAY_FILE).write_text(overlay, encoding="utf-8")
    return d


def _canon(rows: list[dict]) -> dict[str, str]:
    return {r["寫法"]: r["canonical"] for r in rows}


def _gender(rows: list[dict]) -> dict[str, str]:
    return {r["寫法"]: r["性別"] for r in rows}


def _restore(old):
    if old is None:
        os.environ.pop("BOOKCLUB_DATA_DIR", None)
    else:
        os.environ["BOOKCLUB_DATA_DIR"] = old


class _DataDir:
    """暫時把老師資料夾指到 d（測完還原）。"""

    def __init__(self, d: Path):
        self.d = d

    def __enter__(self):
        self.old = os.environ.get("BOOKCLUB_DATA_DIR")
        os.environ["BOOKCLUB_DATA_DIR"] = str(self.d)
        return self.d

    def __exit__(self, *a):
        _restore(self.old)


def test_no_overlay_same_as_before():
    d = _dir()
    rows = names.load_roster(d / "名冊.csv")
    assert [(r["寫法"], r["canonical"], r["代號"]) for r in rows] == [
        ("王甲", "王甲", "Ann"), ("小甲", "王甲", "Ann"), ("王佳", "王佳", "Bob"), ("李乙", "李乙", "Cat"),
        ("李一", "李一", "Dan"), ("趙丙", "趙丙", "Eve"), ("孫丁", "孫丁", "Fay")]
    assert all(r["原本canonical"] == r["canonical"] for r in rows)
    assert _gender(rows)["李乙"] == "男" and _gender(rows)["趙丙"] == ""
    assert names.load_roster(d / "名冊.csv", overlay=False) == rows
    assert names.load_overlay(d / names.OVERLAY_FILE) == EMPTY_OVERLAY
    assert names.load_roster(d / "沒有這個檔.csv") == []


def test_same_person_same_canonical():
    d = _dir(overlay="寫法,正確名字,性別\n王佳,王甲,\n")
    rows = names.load_roster(d / "名冊.csv")
    c = _canon(rows)
    assert c["王佳"] == "王甲" and c["王甲"] == "王甲" and c["小甲"] == "王甲"
    assert [r["原本canonical"] for r in rows if r["寫法"] == "王佳"] == ["王佳"]
    # 其他寫法一起算：這一列有好幾個寫法，全部改
    d2 = _dir(overlay="寫法,正確名字,性別\n王甲,王佳,\n")
    c2 = _canon(names.load_roster(d2 / "名冊.csv"))
    assert c2["王甲"] == "王佳" and c2["小甲"] == "王佳"
    assert (d / "名冊.csv").read_text(encoding="utf-8") == ROSTER, "名冊原檔沒動"
    # overlay=False 不疊加；檔名不是 名冊.csv 也不疊加
    assert _canon(names.load_roster(d / "名冊.csv", overlay=False))["王佳"] == "王佳"
    (d / "別的名冊.csv").write_text(ROSTER, encoding="utf-8")
    assert _canon(names.load_roster(d / "別的名冊.csv"))["王佳"] == "王佳"


def test_target_missing_self_and_cycle_ignored():
    ov = ("寫法,正確名字,性別\n"
          "李一,李一,\n"          # 指向自己
          "趙丙,孫丁,\n"          # 環：趙丙→孫丁→趙丙
          "孫丁,趙丙,\n"
          "李乙,趙丙,\n")         # 指進環裡：也不改
    d = _dir(overlay=ov)
    got = names.load_overlay(d / names.OVERLAY_FILE)
    assert got["對照"] == {}
    why = {(x["寫法"], x["原因"]) for x in got["忽略"]}
    assert ("李一", "指向自己") in why and not any(w == "正確名字不在名冊" for _, w in why)
    assert {("趙丙", "對照有環"), ("孫丁", "對照有環"), ("李乙", "對照有環")} <= why
    rows = names.load_roster(d / "名冊.csv")
    assert all(r["canonical"] == r["原本canonical"] for r in rows)
    rep = names.overlay_report(d / "名冊.csv")
    assert rep["忽略數"] == len(got["忽略"]) and sum(rep["忽略原因"].values()) == rep["忽略數"]
    assert "李一" not in str(rep) and "趙丙" not in str(rep), "報告只有數字，不含名字"


def test_target_not_in_roster_is_added():
    # 王佳、小甲所在的列都指向報名名單的真名（不在名冊）；同一個真名只加一次
    d = _dir(overlay="寫法,正確名字,性別\n王佳,陳真名,女\n王甲,陳真名,\n李一,別人,\n")
    ov = names.load_overlay(d / names.OVERLAY_FILE)
    assert ov["對照"] == {"王佳": "陳真名", "王甲": "陳真名", "李一": "別人"} and ov["忽略"] == []
    rows = names.load_roster(d / "名冊.csv")
    c = _canon(rows)
    assert c["王佳"] == c["王甲"] == c["小甲"] == "陳真名" and c["李一"] == "別人"
    assert [r["寫法"] for r in rows].count("陳真名") == 1, "唸對的名字加成一個寫法，只加一次"
    me = [r for r in rows if r["寫法"] == "陳真名"][0]
    assert me["canonical"] == "陳真名" and me["原本canonical"] == "陳真名" and me["代號"] == "" and me["性別"] == "女"
    assert _gender(rows)["王甲"] == "女" and _gender(rows)["小甲"] == "女", "性別以最終正確名字為單位"
    rep = names.overlay_report(d / "名冊.csv")
    assert rep["新增正確名字數"] == 2 and rep["忽略數"] == 0
    # 沒補充檔：不多出人
    assert "陳真名" not in _canon(names.load_roster(_dir() / "名冊.csv"))


def test_chain_to_person_not_in_roster():
    d = _dir(overlay="寫法,正確名字,性別\n王佳,王甲,\n王甲,陳真名,男\n")
    c = _canon(names.load_roster(d / "名冊.csv"))
    assert c["王佳"] == c["王甲"] == c["小甲"] == c["陳真名"] == "陳真名"
    g = _gender(names.load_roster(d / "名冊.csv"))
    assert g["王佳"] == "男" and g["陳真名"] == "男"
    # 鏈上有環還是整條不算；指向自己（不在名冊的名字是別人，不算自己）
    d2 = _dir(overlay="寫法,正確名字,性別\n王佳,王甲,\n王甲,王佳,\n李一,李一,\n")
    assert all(r["canonical"] == r["原本canonical"] for r in names.load_roster(d2 / "名冊.csv"))


def test_gender_conflict_for_person_not_in_roster():
    d = _dir(overlay="寫法,正確名字,性別\n王佳,陳真名,女\n王甲,陳真名,男\n")
    rows = names.load_roster(d / "名冊.csv")
    # 同一個最終正確名字底下各列說法不同 → 都當沒填（不是各拿各的），陳真名本人也沒填
    assert _gender(rows)["王佳"] == "" and _gender(rows)["王甲"] == "" and _gender(rows)["小甲"] == ""
    assert _gender(rows)["陳真名"] == ""
    assert names.overlay_report(d / "名冊.csv")["性別衝突數"] == 1
    d3 = _dir(overlay="寫法,正確名字,性別\n王佳,陳真名,女\n王甲,陳真名,F\n")   # 說法一致：全部套同一個
    g3 = _gender(names.load_roster(d3 / "名冊.csv"))
    assert g3["王佳"] == g3["王甲"] == g3["小甲"] == g3["陳真名"] == "女"
    d2 = _dir(overlay="寫法,正確名字,性別\n王佳,陳真名,女\n趙丙,陳真名,\n")   # 趙丙沒填性別 → 跟著陳真名（女）
    assert _gender(names.load_roster(d2 / "名冊.csv"))["趙丙"] == "女"


def test_chain_resolves_to_last():
    d = _dir(overlay="寫法,正確名字,性別\n王佳,王甲,\n王甲,李乙,\n")
    ov = names.load_overlay(d / names.OVERLAY_FILE)
    assert ov["對照"] == {"王佳": "李乙", "王甲": "李乙"}
    c = _canon(names.load_roster(d / "名冊.csv"))
    assert c["王佳"] == c["王甲"] == c["小甲"] == "李乙"


def test_gender_fills_blank_but_never_overrides():
    d = _dir(overlay="寫法,正確名字,性別\n王甲,,女\n趙丙,,男\n李乙,,女\n孫丁,,女\n")
    g = _gender(names.load_roster(d / "名冊.csv"))
    assert g["王甲"] == "女" and g["小甲"] == "女" and g["趙丙"] == "男"
    assert g["李乙"] == "男", "名冊有填的不被蓋（兩邊不同以名冊為準）"
    assert g["孫丁"] == "女"
    rep = names.overlay_report(d / "名冊.csv")
    assert rep["性別衝突數"] == 1 and rep["補上性別數"] == 2 and rep["有補充檔"] is True


def test_gender_follows_final_person():
    # 王佳 自己沒有性別 → 用王甲（補充檔給的女）；李一 → 李乙（名冊男）；鏈：趙丙→王佳→王甲
    d = _dir(overlay="寫法,正確名字,性別\n王佳,王甲,\n王甲,,女\n李一,李乙,\n趙丙,王佳,\n")
    g = _gender(names.load_roster(d / "名冊.csv"))
    assert g["王佳"] == "女" and g["李一"] == "男" and g["趙丙"] == "女"
    # 補充檔給的性別跟名冊上那位（目標）不同＝衝突：名冊有填的照用，補充的當沒填，同一個人兩列一致
    d2 = _dir(overlay="寫法,正確名字,性別\n王佳,李乙,女\n")
    g2 = _gender(names.load_roster(d2 / "名冊.csv"))
    assert g2["王佳"] == g2["李乙"] == "男" and names.overlay_report(d2 / "名冊.csv")["性別衝突數"] == 1


def test_gender_words_like_main():
    # main 的寫法：開頭是男／女就算（男生、女士⋯⋯）；再認 M／F、Male／Female
    for raw, want in [("女生", "女"), ("男生", "男"), ("男士", "男"), ("女士", "女"), ("女 ", "女"), ("男同學", "男"), ("Female ", "女")]:
        assert names.normalize_gender(raw) == want, raw
    d = _dir(roster=ROSTER.replace("趙丙,,Eve,,", "趙丙,,Eve,,女生").replace("孫丁,,Fay,,女", "孫丁,,Fay,,男士"))
    with _DataDir(d):
        assert students.roster_gender("趙丙") == "女" and students.roster_gender("孫丁") == "男"


def test_target_is_someone_elses_alias_points_to_owner():
    # 正確名字寫的是別人的其他寫法（小甲 是王甲的）→ 改解成擁有它的那一列的中文名，兩邊一致
    d = _dir(overlay="寫法,正確名字,性別\n王佳,小甲,\n")
    ov = names.load_overlay(d / names.OVERLAY_FILE)
    assert ov["對照"] == {"王佳": "王甲"} and [x["原因"] for x in ov["忽略"]] == [names.ALIAS_REDIRECT]
    c = _canon(names.load_roster(d / "名冊.csv"))
    assert c["王佳"] == c["王甲"] == c["小甲"] == "王甲"
    assert names.overlay_report(d / "名冊.csv")["忽略原因"] == {names.ALIAS_REDIRECT: 1}


def test_report_has_numbers_only_with_duplicates_and_self_with_gender():
    d = _dir(overlay="寫法,正確名字,性別\n王佳,王甲,\n王佳,李乙,女\n趙丙,趙丙,女\n李一,李一,\n")
    rep = names.overlay_report(d / "名冊.csv")
    assert rep["重複數"] == 1 and rep["忽略原因"] == {names.DUPLICATE: 1, "指向自己": 1}, "指向自己但有填性別不算忽略"
    assert rep["對照數"] == 1 and rep["忽略數"] == 2
    assert _gender(names.load_roster(d / "名冊.csv"))["趙丙"] == "女", "性別照用"
    assert not any(n in str(rep) for n in ("王佳", "王甲", "李乙", "趙丙", "李一"))


def test_gender_spellings():
    for raw, want in [("F", "女"), ("f", "女"), ("Female", "女"), ("女性", "女"), (" 女 ", "女"),
                      ("M", "男"), ("male", "男"), ("MALE", "男"), ("男性", "男"), ("x", ""), ("不明", ""), ("", "")]:
        assert names.normalize_gender(raw) == want, raw
    d = _dir(overlay="寫法,正確名字,性別\n趙丙,,Female\n王佳,,M\n")
    g = _gender(names.load_roster(d / "名冊.csv"))
    assert g["趙丙"] == "女" and g["王佳"] == "男"
    d = _dir(roster=ROSTER.replace("李乙,,Cat,,男", "李乙,,Cat,,Male"))   # 名冊裡的拼法也認
    assert _gender(names.load_roster(d / "名冊.csv"))["李乙"] == "男"


def test_roster_gender_uses_overlay():
    d = _dir(overlay="寫法,正確名字,性別\n王佳,王甲,\n王甲,,F\n趙丙,,\n")
    with _DataDir(d):
        assert students.roster_gender("王佳") == "女"      # 指到王甲，王甲補充檔是 F
        assert students.roster_gender("小甲") == "女"      # 其他寫法
        assert students.roster_gender("李乙") == "男"      # 名冊有填
        assert students.roster_gender("李一") is None       # 都沒有
        assert students.roster_gender("沒這個人") is None and students.roster_gender(None) is None
    d = _dir(overlay="寫法,正確名字,性別\n王佳,陳真名,女\n")
    with _DataDir(d):
        assert students.roster_gender("陳真名") == "女", "唸對的名字（名冊沒有、由補充檔新增）也查得到"
        assert students.roster_gender("王佳") == "女"


def test_bad_overlay_files_do_not_raise():
    base = names.load_roster(_dir() / "名冊.csv")
    for content in ["", "\n", "亂七八糟\n沒有表頭\n", "名字,別名\n王佳,王甲\n", "寫法,正確名字,性別\n\"壞引號,王甲\n"]:
        d = _dir(overlay=content)
        rows = names.load_roster(d / "名冊.csv")
        assert [(r["寫法"], r["canonical"]) for r in rows] == [(r["寫法"], r["canonical"]) for r in base], content
        names.load_overlay(d / names.OVERLAY_FILE)
        names.overlay_report(d / "名冊.csv")
    d = _dir()
    (d / names.OVERLAY_FILE).write_bytes(b"\xff\xfe\x00\xff\xff\xff")   # 既不是 UTF-8 也不是 Big5
    assert _canon(names.load_roster(d / "名冊.csv"))["王佳"] == "王佳"
    assert names.load_overlay(d / "不存在.csv") == EMPTY_OVERLAY
    d = _dir()   # Big5 的補充檔讀得了
    (d / names.OVERLAY_FILE).write_bytes("寫法,正確名字,性別\n王佳,王甲,女\n".encode("cp950"))
    assert _canon(names.load_roster(d / "名冊.csv"))["王佳"] == "王甲"


def test_example_overlay_rows_are_skipped():
    d = _dir(overlay="寫法,正確名字,性別\n範例同學,王甲,女\n")
    assert names.load_overlay(d / names.OVERLAY_FILE)["對照"] == {}
    ex = (REPO_ROOT / "profile.example" / names.OVERLAY_FILE).read_text(encoding="utf-8")
    assert ex.splitlines()[0] == "寫法,正確名字,性別"
    assert profile.example_keys(names.OVERLAY_FILE) == {"範例同學"}


# ---------- 設定包 ----------

def test_profile_export_import_overlay():
    a = _dir(overlay="寫法,正確名字,性別\n王佳,王甲,\n趙丙,,女\n範例同學,王甲,女\n")
    out = profile.export_profile(a / "包.zip", root=a)
    with zipfile.ZipFile(out["檔案"]) as z:
        assert "名冊補充.csv" in z.namelist() and "範例同學" not in z.read("名冊補充.csv").decode("utf-8")
    b = _dir(roster=ROSTER)
    r = profile.import_profile(out["檔案"], root=b)
    assert r["檔案"]["名冊補充.csv"]["新增"] == 2 and r["檔案"]["名冊補充.csv"]["衝突"] == []
    assert _canon(names.load_roster(b / "名冊.csv"))["王佳"] == "王甲"
    again = profile.import_profile(out["檔案"], root=b)   # 再匯一次：不動
    assert again["檔案"]["名冊補充.csv"]["新增"] == 0 and again["衝突數"] == 0
    # #340：本機有一列不同、多一列 → 整份換成包裡的，原檔備份，報告只有數字
    old = "寫法,正確名字,性別\n王佳,李乙,\n趙丙,,女\n李一,李乙,\n"
    (b / "名冊補充.csv").write_text(old, encoding="utf-8")
    p = profile.preview_import(out["檔案"], root=b)
    assert p["需要確認"] and (p["新增"], p["修改"], p["移除"]) == (0, 1, 1), p
    assert (b / "名冊補充.csv").read_text(encoding="utf-8") == old, "預覽不寫檔"
    c = profile.import_profile(out["檔案"], root=b)
    v = c["檔案"]["名冊補充.csv"]
    assert (v["新增"], v["修改"], v["移除"], v["衝突"]) == (0, 1, 1, []) and c["衝突數"] == 0
    assert (b / v["備份"]).read_text(encoding="utf-8") == old
    assert not any(n in str(c) + str(p) for n in ("王佳", "王甲", "趙丙", "李乙"))
    assert _canon(names.load_roster(b / "名冊.csv"))["王佳"] == "王甲"
    # 空的、欄位不對的補充檔不蓋掉本機
    for bad in ("寫法,正確名字,性別\n", "寫法,性別\n王佳,女\n", "", "寫法,正確名字,性別\n範例同學,範例學員,女\n"):
        z = b / "壞.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("名冊補充.csv", bad)
        before = (b / "名冊補充.csv").read_bytes()
        r = profile.import_profile(z, root=b)["檔案"]["名冊補充.csv"]
        assert r["沒換原因"] and not r["有變動"] and (b / "名冊補充.csv").read_bytes() == before, bad
        assert profile.preview_import(z, root=b)["需要確認"] is False
    # 本機沒有這個檔：用設定包的表頭新建
    e = _dir(roster=ROSTER)
    r = profile.import_profile(out["檔案"], root=e)
    assert (e / "名冊補充.csv").is_file()
    s = profile.summary(b)
    assert s["檔案"]["名冊補充.csv"]["筆數"] == 2 and "王佳" not in str(s)
    assert s["檔案"]["名冊補充.csv"]["套用結果"]["對照數"] == 1


def test_profile_import_reports_overlay_numbers_and_difference():
    a = _dir(overlay="寫法,正確名字,性別\n王佳,王甲,\n趙丙,,女\n不在名冊,王甲,男\n")
    z = profile.export_profile(a / "包.zip", root=a)["檔案"]
    b = _dir(roster=ROSTER, overlay="寫法,正確名字,性別\n王佳,李乙,\n趙丙,,男\n")
    r = profile.import_profile(z, root=b)
    c = r["檔案"]["名冊補充.csv"]
    assert (c["新增"], c["修改"], c["移除"]) == (1, 2, 0)
    num = c["套用結果"]
    assert num["對照數"] == 1 and num["忽略數"] == 1   # 「不在名冊」那列算一筆忽略
    assert any(n.startswith("補充檔：1 筆對照") for n in r["提醒"])
    assert not any(n in str(r) for n in ("王佳", "王甲", "李乙", "趙丙"))


def test_profile_overlay_replace_edge_cases_340():
    pack = "寫法,正確名字,性別\n王佳,王甲,\n"

    def zp(files):
        z = _dir(overlay=None) / "包.zip"
        with zipfile.ZipFile(z, "w") as f:
            for n, body in files.items():
                f.writestr(n, body)
        return z

    z = zp({"名冊補充.csv": pack, "說明.txt": "x"})
    # 本機表頭有空白、少一欄：照套用時的讀法算，移除筆數不能寫 0
    b = _dir(overlay="寫法, 正確名字\n趙丙,王甲\n李一,李乙\n")
    p = profile.preview_import(z, root=b)
    assert (p["移除"], p["原檔讀不懂"], p["需要確認"], p["還有其他內容"]) == (2, False, True, False), p
    # 讀不懂的原檔要講；自己加的欄位要講
    b = _dir(overlay="亂,七\n八,糟\n")
    assert profile.preview_import(z, root=b)["原檔讀不懂"]
    b = _dir(overlay="寫法,正確名字,性別,備註\n王佳,李乙,,記一下\n")
    assert profile.preview_import(z, root=b)["不見的欄數"] == 1
    # 空檔：直接放，不跳確認、不留備份
    b = _dir(overlay="")
    assert not profile.preview_import(z, root=b)["需要確認"]
    assert profile.import_profile(z, root=b)["檔案"]["名冊補充.csv"]["備份"] is None
    assert not list(b.glob("*.寫入中")) and not list(b.glob(".*寫入中"))
    # 包裡別的檔壞掉：什麼都不寫
    bad = zp({"名冊補充.csv": pack, "敏感詞.csv": "原詞,替代詞\n甲公司,某公司\n", "settings.toml": "[壞"})
    b = _dir(overlay="寫法,正確名字,性別\n趙丙,,女\n")
    before = {f.name: f.read_bytes() for f in b.iterdir() if f.is_file()}
    for fn in (profile.preview_import, profile.import_profile):
        try:
            fn(bad, root=b)
        except ValueError as e:
            assert "什麼都沒有改" in str(e)
        else:
            raise AssertionError("壞的 settings.toml 要擋下")
    assert {f.name: f.read_bytes() for f in b.iterdir() if f.is_file()} == before
    # 包裡的名冊補充是亂碼：不換、不丟英文錯誤
    r = profile.import_profile(zp({"名冊補充.csv": b"\xff\xfe\x81"}), root=b)["檔案"]["名冊補充.csv"]
    assert "讀不懂" in r["沒換原因"] and not r["有變動"]


def test_profile_old_package_without_overlay():
    a = _dir(overlay=None)
    out = profile.export_profile(a / "包.zip", root=a)
    with zipfile.ZipFile(out["檔案"]) as z:
        assert "名冊補充.csv" not in z.namelist()
    b = _dir(roster=EMPTY_ROSTER, overlay="寫法,正確名字,性別\n王佳,王甲,\n")
    r = profile.import_profile(out["檔案"], root=b)
    assert "名冊補充.csv" not in r["檔案"], "舊包沒有這個檔是正常的"
    assert (b / "名冊補充.csv").read_text(encoding="utf-8").count("\n") == 2, "本機的補充檔不動"
    assert profile.summary(_dir(overlay=None))["檔案"]["名冊補充.csv"]["有檔案"] is False


# ---------- 交接快照 ----------

def _snapshot(data: Path, corpus: str) -> tuple[Path, dict]:
    with _DataDir(data):
        w = Path(tempfile.mkdtemp())
        return w, handoff.build_snapshot(w, corpus)


def _install_snapshot(w: Path, snap: dict) -> None:
    sd = handoff.snapshot_dir(w)
    sd.mkdir(parents=True)
    for n, b in snap.items():
        (sd / n).write_bytes(b)


def _with_empty_other_settings(d: Path) -> Path:
    (d / "敏感詞.csv").write_text("原詞,替代詞\n", encoding="utf-8")
    (d / "發音對照表.csv").write_text("原字,生成用,原因,建立日期\n", encoding="utf-8")
    return d


def test_snapshot_carries_relevant_overlay_rows_and_targets():
    ov = "寫法,正確名字,性別\n王佳,王甲,\n王甲,,女\n李一,李乙,\n趙丙,,男\n孫丁,,\n"
    data = _with_empty_other_settings(_dir(overlay=ov))
    w, snap = _snapshot(data, "今天王佳說李一也在")   # 這一集只出現「王佳」「李一」
    assert set(snap) == set(handoff.SETTING_FILES)
    roster = snap["名冊.csv"].decode("utf-8-sig")
    assert "王佳" in roster and "李一" in roster
    assert "王甲" in roster and "李乙" in roster, "指到的人一併留"
    assert "趙丙" not in roster and "孫丁" not in roster
    ovs = snap["名冊補充.csv"].decode("utf-8-sig")
    assert "王佳" in ovs and "李一" in ovs and "王甲" in ovs, "指到的人自己的補充列也帶（鏈／性別）"
    assert "趙丙" not in ovs and "孫丁" not in ovs
    _install_snapshot(w, snap)   # 讀回來：快照那份名冊疊加後跟原本一致
    assert handoff.has_snapshot(w)
    rows = names.load_roster(handoff.setting_path(w, "名冊.csv"))
    assert _canon(rows)["王佳"] == "王甲" and _canon(rows)["李一"] == "李乙"
    assert _gender(rows)["王佳"] == "女" and _gender(rows)["李一"] == "男"
    with _DataDir(_dir(roster=EMPTY_ROSTER)):   # 本機是空的，只靠快照
        assert students.roster_gender("王佳", w) == "女"


def test_snapshot_keeps_rows_pointing_outside_roster():
    ov = "寫法,正確名字,性別\n王佳,陳真名,女\n趙丙,別人,男\n"
    w, snap = _snapshot(_with_empty_other_settings(_dir(overlay=ov)), "王佳來了")
    ovs = snap["名冊補充.csv"].decode("utf-8-sig")
    assert "王佳" in ovs and "陳真名" in ovs and "趙丙" not in ovs, "列完整留著，不因正確名字不在快照名冊而丟"
    assert "陳真名" not in snap["名冊.csv"].decode("utf-8-sig")
    _install_snapshot(w, snap)
    rows = names.load_roster(handoff.setting_path(w, "名冊.csv"))
    assert _canon(rows)["王佳"] == "陳真名" and _canon(rows)["陳真名"] == "陳真名" and _gender(rows)["陳真名"] == "女"
    with _DataDir(_dir(roster=EMPTY_ROSTER)):
        assert students.roster_gender("陳真名", w) == "女"


def test_snapshot_keeps_row_when_only_correct_name_in_text():
    # 這一集的文字只出現「正確名字」（陳真名，名冊沒有），沒出現王佳 → 那一列與王佳的名冊列照樣帶，快照才認得陳真名
    ov = "寫法,正確名字,性別\n王佳,陳真名,女\n趙丙,別人,男\n李一,李乙,\n"
    w, snap = _snapshot(_with_empty_other_settings(_dir(overlay=ov)), "今天陳真名說她很開心，還有李乙")
    ovs, ros = snap["名冊補充.csv"].decode("utf-8-sig"), snap["名冊.csv"].decode("utf-8-sig")
    assert "王佳" in ovs and "陳真名" in ovs and "王佳" in ros
    assert "趙丙" not in ovs and "趙丙" not in ros and "別人" not in ovs
    assert "李一" in ovs and "李乙" in ros, "指到的人在名冊、只出現被指的一邊：那一列與被指的人都帶"
    _install_snapshot(w, snap)
    with _DataDir(_dir(roster=EMPTY_ROSTER)):
        rows = names.load_roster(handoff.setting_path(w, "名冊.csv"))
        assert _canon(rows)["王佳"] == "陳真名" and any(r["寫法"] == "陳真名" for r in rows)
        assert students.roster_gender("陳真名", w) == "女"


def test_snapshot_without_overlay_stays_three_files():
    w, snap = _snapshot(_with_empty_other_settings(_dir()), "王佳來了")
    assert set(snap) == set(handoff.REQUIRED_SETTING_FILES)
    assert handoff.snapshot_counts(snap) == {"名冊": 1, "敏感詞": 0, "發音對照表": 0}
    # 補充檔裡沒有這一集的人 → 也不放
    _w2, snap2 = _snapshot(_with_empty_other_settings(_dir(overlay="寫法,正確名字,性別\n趙丙,,男\n")), "王佳來了")
    assert "名冊補充.csv" not in snap2


def test_has_snapshot_ignores_overlay_file():
    w = Path(tempfile.mkdtemp())
    sd = handoff.snapshot_dir(w)
    sd.mkdir(parents=True)
    for n in handoff.REQUIRED_SETTING_FILES:   # 舊版交接包：只有三個
        (sd / n).write_text("x\n", encoding="utf-8")
    assert handoff.has_snapshot(w)
    (sd / "名冊補充.csv").write_text("寫法,正確名字,性別\n", encoding="utf-8")
    assert handoff.has_snapshot(w)
    assert set(handoff.build_snapshot(w)) == set(handoff.SETTING_FILES)
    (sd / "名冊.csv").unlink()
    assert not handoff.has_snapshot(w), "三個少一個就不是快照（補充檔不算）"


def test_snapshot_old_pack_missing_overlay_reads_fine():
    w = Path(tempfile.mkdtemp())
    sd = handoff.snapshot_dir(w)
    sd.mkdir(parents=True)
    (sd / "名冊.csv").write_text(ROSTER, encoding="utf-8")
    with _DataDir(_dir(overlay="寫法,正確名字,性別\n王佳,王甲,\n")):   # 本機有補充檔，快照沒有
        c = _canon(names.load_roster(handoff.setting_path(w, "名冊.csv")))
        assert c["王佳"] == "王佳", "快照那份不吃本機的補充檔（快照是這一集定下來的樣子）"


def test_profile_import_overlay_only_does_not_say_voices_missing():
    """#332：設定包只有補充檔、這台電腦本來就有聲線時，匯入說明不要讓人以為少了聲線。"""
    a = _dir(overlay="寫法,正確名字,性別\n趙丙,,女\n")
    z = Path(tempfile.mkdtemp()) / "只有補充檔.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("名冊補充.csv", "寫法,正確名字,性別\n趙丙,,女\n")
    b = _dir(roster=ROSTER)
    (b / "聲線" / "候選_0928").mkdir(parents=True, exist_ok=True)   # 第 4 步真的用得到的聲線：候選資料夾裡的 男N.wav ＋同名 .txt
    (b / "聲線" / "候選_0928" / "男1.wav").write_bytes(b"RIFF")
    (b / "聲線" / "候選_0928" / "男1.txt").write_text("假的", encoding="utf-8")
    text = profile.import_profile(z, root=b)["匿名聲線"]["說明"]
    assert "維持原樣" in text and "請跟給你設定包的人要" not in text, text
    c = _dir(roster=ROSTER)   # 這台也沒有聲線：照舊明講設定包裡沒有、第 4 步需要
    assert "第 4 步學員重念需要" in profile.import_profile(z, root=c)["匿名聲線"]["說明"]
    assert a


# ---------- R5：同一個人底下性別不一致、補充檔邊界 ----------

def _gender_case(roster_rows: str, overlay: str) -> tuple[dict, dict]:
    d = _dir(roster="中文名,其他寫法,英文代號,聲線,性別\n" + roster_rows, overlay=overlay)
    rows = names.load_roster(d / "名冊.csv")
    return _gender(rows), names.overlay_report(d / "名冊.csv")


def test_gender_target_own_supplement_counts_in_conflict():
    # 目標（乙乙）自己的補充是男、來源（甲甲）的補充是女：兩邊都當沒填、算一個衝突
    g, rep = _gender_case("甲甲,,,,\n乙乙,,,,\n", "寫法,正確名字,性別\n甲甲,乙乙,女\n乙乙,,男\n")
    assert g["甲甲"] == g["乙乙"] == "" and rep["性別衝突數"] == 1


def test_gender_target_roster_wins_over_source_supplement():
    g, rep = _gender_case("甲甲,,,,\n乙乙,,,,男\n", "寫法,正確名字,性別\n甲甲,乙乙,女\n")
    assert g["甲甲"] == g["乙乙"] == "男" and rep["性別衝突數"] == 1, "名冊有填的不被蓋；同一個人兩列要一樣"
    g, rep = _gender_case("甲甲,,,,\n乙乙,,,,男\n", "寫法,正確名字,性別\n甲甲,乙乙,男\n")
    assert g["甲甲"] == g["乙乙"] == "男" and rep["性別衝突數"] == 0, "說法一致不算衝突"


def test_gender_two_roster_rows_disagree_after_merge_both_blank():
    g, rep = _gender_case("甲甲,,,,女\n乙乙,,,,男\n己己,,,,女\n", "寫法,正確名字,性別\n甲甲,乙乙,\n")
    assert g["甲甲"] == g["乙乙"] == "" and rep["性別衝突數"] == 1
    assert g["己己"] == "女", "沒被併的人不受影響"
    g, _ = _gender_case("甲甲,,,,女\n乙乙,,,,男\n", "")   # 沒有對照＝各是各的，跟 main 一樣
    assert g["甲甲"] == "女" and g["乙乙"] == "男"


# ---------- R5：_parse_overlay 邊界 ----------

def test_parse_duplicate_key_uses_first_row_only():
    d = _dir(overlay="寫法,正確名字,性別\n王佳,,\n王佳,王甲,女\n")   # 第一筆沒填任何東西；第二筆整列不用
    ov = names.load_overlay(d / names.OVERLAY_FILE)
    assert ov["對照"] == {} and ov["性別"] == {} and ov["忽略"] == [{"寫法": "王佳", "原因": names.DUPLICATE}]
    d2 = _dir(overlay="寫法,正確名字,性別\n王佳,王甲,男\n王佳,李乙,女\n")
    ov2 = names.load_overlay(d2 / names.OVERLAY_FILE)
    assert ov2["對照"] == {"王佳": "王甲"} and ov2["性別"] == {"王佳": "男"}


def test_parse_target_is_own_other_spelling_records_one_ignore():
    d = _dir(overlay="寫法,正確名字,性別\n王甲,小甲,\n")   # 小甲 是王甲自己的其他寫法
    rep = names.overlay_report(d / "名冊.csv")
    assert rep["忽略數"] == 1 and rep["忽略原因"] == {"指向自己": 1} and rep["對照數"] == 0
    d2 = _dir(overlay="寫法,正確名字,性別\n王佳,小甲,\n")   # 別人的其他寫法：照舊改指向王甲，記一筆
    rep2 = names.overlay_report(d2 / "名冊.csv")
    assert rep2["忽略原因"] == {names.ALIAS_REDIRECT: 1} and rep2["對照數"] == 1


def test_overlay_report_without_local_roster_counts_overlay_itself():
    d = _dir(roster=None, overlay="寫法,正確名字,性別\n王佳,王甲,\n趙丙,陳真名,\n趙丙,別人,\n")
    rep = names.overlay_report(d / "名冊.csv")
    assert rep["有補充檔"] is True and rep["對照數"] == 2 and rep["重複數"] == 1 and rep["新增正確名字數"] == 2
    assert rep["補上性別數"] == 0 and rep["性別衝突數"] == 0 and rep["警告"] is None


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
