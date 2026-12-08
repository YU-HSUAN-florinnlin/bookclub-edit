"""12-04 #326 代號依性別配對：性別依據（名冊＞聲音＞AI 推測）、衝突當作不知道、性別不明不配、名單用完留白、英文撞名、
畫面資料的新欄位。全部假資料，不跑模型。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_code_gender.py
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
# 名冊：小美女、阿明男、其他三位沒填性別；阿華有英文寫法 Sara（跟「莎拉」的英文一樣）
(_DATA / "名冊.csv").write_text("中文名,其他寫法,性別\n小美,美美,女\n阿明,,男\n阿華,Sara,\n阿玉,,\n阿誠,,\n", encoding="utf-8")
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


def _people(w: Path, rows: list[tuple[str, str]]) -> None:
    """人名清單：[(名字, 性別)]。"""
    wd.write_json(personnames.people_path(w), {"人名": [
        {"id": f"P{i:03d}", "名字": n, "其他寫法": [], "是誰": "學員", "說明": "", "名冊本名": None, "句子": [],
         "次數": 1, "老師說": 1, "學員說": 0, "第一次": 30.0 + i, "性別": g} for i, (n, g) in enumerate(rows, 1)], "模型": "假的"})


def _pick(w: Path, student: str, real: str) -> None:
    t = wd.read_json(turns_mod.turns_path(w))
    t["學員"].setdefault(student, {"秒數": 10.0, "段數": 1, "點名線索": {}})["本名"] = real
    wd.write_json(turns_mod.turns_path(w), t)


def test_new_pool_two_chars_and_order_kept():
    assert epcodes.CODE_POOL_F[:2] == ("安娜", "貝拉") and epcodes.CODE_POOL_M[:2] == ("傑克", "湯姆")
    assert epcodes.CODE_POOL_F[-13:] == ("莎拉", "蘇菲", "艾咪", "溫蒂", "柔伊", "緹娜", "艾拉", "瑪莉", "蕾拉", "海倫", "琳達", "瑞秋", "雪莉")
    assert epcodes.CODE_POOL_M[-8:] == ("亞當", "尼克", "麥斯", "威爾", "傑森", "路克", "東尼", "約翰")
    assert len(set(epcodes.CODE_POOL)) == len(epcodes.CODE_POOL) == 50
    assert epcodes.suggest_chinese("sara") == "莎拉" and epcodes.suggest_chinese("JOHN") == "約翰"
    assert epcodes.code_pool_gender("蕾拉") == "女" and epcodes.code_pool_gender("東尼") == "男" and epcodes.code_pool_gender("Amy") is None


def test_gender_priority_and_conflicts():
    w = _new()
    _people(w, [("阿華", "男"), ("阿玉", "女"), ("阿誠", "不確定")])
    _pitch(w, {"學員1": {"hz": 118}, "學員2": {"hz": 118}})
    # 名冊最優先
    assert epcodes.code_gender(w, "小美") == ("女", "名冊") and epcodes.person_gender(w, "阿明") == ("男", "名冊")
    # 只有 AI 推測
    assert epcodes.code_gender(w, "阿華") == ("男", "AI 推測")
    assert epcodes.code_gender(w, "阿誠") == (None, "沒依據") and epcodes.code_gender(w, None) == (None, "沒依據")
    # 聲音（阿華選在學員1：男聲）與 AI 一致 → 聲音優先
    _pick(w, "學員1", "阿華")
    assert epcodes.code_gender(w, "阿華") == ("男", "聲音")
    # 聲音與 AI 相反：阿玉 AI 說女、聲音是男 → 兩邊判斷不一樣
    _pick(w, "學員2", "阿玉")
    assert epcodes.code_gender(w, "阿玉") == (None, "兩邊判斷不一樣")
    # 只有聲音（人名清單沒有這個人）
    wd.write_json(personnames.people_path(w), {"人名": [], "模型": "假的"})
    assert epcodes.code_gender(w, "阿玉") == ("男", "聲音")


def test_same_person_conflicting_ai_guess_is_unknown():
    w = _new()
    wd.write_json(personnames.people_path(w), {"人名": [
        {"id": "P001", "名字": "阿華", "其他寫法": ["華華"], "是誰": "學員", "說明": "", "名冊本名": None, "句子": [],
         "次數": 1, "老師說": 1, "學員說": 0, "第一次": 30.0, "性別": "男"},
        {"id": "P002", "名字": "華華", "其他寫法": [], "是誰": "學員", "說明": "", "名冊本名": "阿華", "句子": [],
         "次數": 1, "老師說": 1, "學員說": 0, "第一次": 31.0, "性別": "女"}], "模型": "假的"})
    assert epcodes.code_gender(w, "阿華") == (None, "沒依據")


def test_pick_code_blank_when_unknown_or_exhausted_and_english_clash():
    w = _new()
    assert epcodes.pick_code(w, None, {}) is None
    # 阿華的其他寫法 Sara＝「莎拉」的英文：女名單挑代號時要跳過莎拉
    pool = [c for c in epcodes.CODE_POOL_F if c != "莎拉"]
    # 女名單：全部用掉，只剩莎拉（撞英文名）→ 視同用完
    taken = {f"x{i}": c for i, c in enumerate(pool)}
    assert epcodes.pick_code(w, "女", taken) is None
    assert "莎拉" in epcodes.clashes(w) and epcodes.clashes(w)["莎拉"] == ["阿華"]
    # 不分大小寫；人名清單裡的英文寫法也算
    _people(w, [("tOM", "男")])
    assert "湯姆" in epcodes.clashes(w)
    taken_m = {f"x{i}": c for i, c in enumerate(c for c in epcodes.CODE_POOL_M if c != "湯姆")}
    assert epcodes.pick_code(w, "男", taken_m) is None
    # 不拿另一性別遞補
    assert epcodes.pick_code(w, "男", {f"x{i}": c for i, c in enumerate(epcodes.CODE_POOL_M)}) is None


def test_auto_assign_blank_reasons_and_basis():
    w = _new()
    _people(w, [("阿華", "女")])
    _pitch(w, {"學員1": {"hz": 118}, "學員2": {"hz": 118}, "學員3": {"hz": 168}})
    for stu, real in (("學員1", "小美"), ("學員2", "阿玉"), ("學員3", "阿誠")):
        _pick(w, stu, real)
    r = epcodes.auto_assign(w)
    # 小美：名冊女；阿玉：聲音男；阿誠：聲音不確定、AI 沒有 → 留白
    assert r["②"] == 2 and r["留白"] == ["阿誠"] and r["留白原因"] == {"阿誠": "沒依據"}
    assert r["依據"]["小美"] == "名冊" and r["依據"]["阿玉"] == "聲音" and not r["代號不夠"]
    codes = epcodes.episode_codes(w)
    assert codes["小美"] in epcodes.CODE_POOL_F and codes["阿玉"] in epcodes.CODE_POOL_M and "阿誠" not in codes
    assert wd.read_json(epcodes.auto_path(w))["依據"] == {"小美": "名冊", "阿玉": "聲音"}
    ab = epcodes.auto_basis(w)   # ③ 名冊上的人（老師講到的阿明）也一起配、依據是名冊
    assert ab["小美"] == "名冊" and ab["阿玉"] == "聲音" and ab.get("阿明") == "名冊" and "阿誠" not in ab


def test_auto_assign_pool_exhausted_leaves_blank():
    w = _new()
    _pick(w, "學員1", "小美")
    taken = {f"用{i}": c for i, c in enumerate(epcodes.CODE_POOL_F)}   # 女名單全部被別人用了
    t = wd.read_json(turns_mod.turns_path(w))
    t["本名代號"] = taken
    wd.write_json(turns_mod.turns_path(w), t)
    r = epcodes.auto_assign(w)
    assert r["②"] == 0 and r["留白"] == ["小美"] and r["留白原因"]["小美"] == "女名用完" and r["代號不夠"] is True
    assert "小美" not in epcodes.episode_codes(w)


def test_auto_three_marks_basis_and_page_data_fields():
    w = _new()
    assert epcodes.auto_initial(w)["③"] == 2
    rows = {u["名字"]: u for u in personnames.mentioned(w)}
    assert rows["小美"]["自動配依據"] == "名冊" and rows["阿明"]["自動配依據"] == "名冊"
    assert rows["小美"]["AI 推測性別"] is None
    # AI 推測性別只給名冊外的名字：名冊上的小美就算人名清單有女也不給，名冊外的阿強才給
    _people(w, [("小美", "女"), ("阿強", "女")])
    rows = {u["名字"]: u for u in personnames.mentioned(w)}
    assert rows["小美"]["AI 推測性別"] is None and rows["阿強"]["AI 推測性別"] == "女", rows
    # 畫面資料新欄位（GET /api/review 的 data）
    data = review.page_data(w)
    assert data["自動配依據"]["小美"] == "名冊" and data["代號性別"]["小美"] == "女" and data["代號性別"]["阿明"] == "男"
    # 聲線性別與代號性別不一致才提示（測試環境沒有聲線檔，直接餵 people 的聲線欄）
    codes = epcodes.episode_codes(w)
    people = {"學員1": {"本名": "小美", "聲線": {"性別": "男"}}, "學員2": {"本名": "阿明", "聲線": {"性別": "男"}},
              "學員3": {"本名": "阿華", "聲線": {"性別": "女"}}, "學員4": {"聲線": {"性別": "女"}}}
    assert review.code_gender_fields(w, people, codes)["聲線性別不一致"] == {"學員1": "代號是女名，聲線是男聲"}
    # 人手動換代號 → 不再列自動配依據
    turns_mod.set_name_code(w, "小美", "傑克")
    assert "小美" not in review.page_data(w)["自動配依據"]


# ---------- 12-04 #326 審查修正（F2） ----------

def test_roster_gender_accepts_common_spellings():
    """名冊性別欄：F／Female／女性／M／Male／男性（不分大小寫、去空白）都認得；認不得的當沒填，依據仍是「沒依據」。"""
    rows = [("甲", " f "), ("乙", "MALE"), ("丙", "女性"), ("丁", "Male "), ("戊", "男生"), ("己", "不詳"), ("庚", "")]
    (_DATA / "名冊.csv").write_text("中文名,其他寫法,性別\n" + "".join(f"{n},,{g}\n" for n, g in rows), encoding="utf-8")
    try:
        w = _new()
        got = {n: students.roster_gender(n, w) for n, _ in rows}
        assert got == {"甲": "女", "乙": "男", "丙": "女", "丁": "男", "戊": "男", "己": None, "庚": None}, got
        assert epcodes.code_gender(w, "甲") == ("女", "名冊") and epcodes.code_gender(w, "己") == (None, "沒依據")
        cache: dict = {}
        assert students.roster_gender("乙", w, cache) == "男" and "roster_rows" in cache   # 快取版同樣答案
    finally:
        (_DATA / "名冊.csv").write_text("中文名,其他寫法,性別\n小美,美美,女\n阿明,,男\n阿華,Sara,\n阿玉,,\n阿誠,,\n", encoding="utf-8")


def test_clash_first_word_and_homophones():
    """撞名：英文取第一個詞比對（Sara Lin、Sara-Lin、SARA 都算 Sara）；新兩字名的常見同音異寫也算。"""
    w = _new()
    base = {c: c for c in epcodes.CODE_POOL}
    for spell in ["SARA ", "Sara Lin", "Sara-Lin", "sara"]:
        _people(w, [(spell, "女")])
        (_DATA / "名冊.csv").write_text("中文名,其他寫法,性別\n小美,,女\n", encoding="utf-8")
        assert "莎拉" in epcodes.clashes(w), spell
    for variant, code in [("沙拉", "莎拉"), ("瑪麗", "瑪莉"), ("艾米", "艾咪"), ("柔依", "柔伊"), ("蕾菈", "蕾拉"),
                          ("蘇非", "蘇菲"), ("蒂娜", "緹娜"), ("邁斯", "麥斯"), ("杰森", "傑森"), ("盧克", "路克"), ("湯尼", "東尼")]:
        _people(w, [(variant, "不確定")])
        assert code in epcodes.clashes(w), (variant, code)
        pool = epcodes.CODE_POOL_F if code in epcodes.CODE_POOL_F else epcodes.CODE_POOL_M
        taken = {f"x{i}": c for i, c in enumerate(c for c in pool if c != code)}
        assert epcodes.pick_code(w, epcodes.code_pool_gender(code), taken) is None   # 只剩撞名的那個＝用完
    _people(w, [("小美", "女")])
    assert "莎拉" not in epcodes.clashes(w) and "傑克" not in epcodes.clashes(w)
    (_DATA / "名冊.csv").write_text("中文名,其他寫法,性別\n小美,美美,女\n阿明,,男\n阿華,Sara,\n阿玉,,\n阿誠,,\n", encoding="utf-8")
    assert base


def test_ai_gender_merges_same_person_decision():
    """③ 選了「是上面的學員」：兩列併成同一人再看衝突（一女一男＝AI 推測不一致、不能只看其中一列）。"""
    w = _new()
    _people(w, [("壬空", "女"), ("阿壬", "男")])
    assert personnames.ai_gender(w, "壬空") == ("女", "AI 推測")   # 還沒併：只看自己那列
    wd.write_json(personnames.decisions_path(w), {"阿壬": {"做法": "是上面的學員", "同一人": "壬空", "代號": None}})
    assert personnames.ai_gender(w, "壬空") == (None, "AI 推測不一致")
    assert personnames.ai_gender(w, "阿壬") == (None, "AI 推測不一致")
    assert epcodes.code_gender(w, "壬空") == (None, "沒依據")   # 沒有名冊、聲音：不配
    # 兩列都是女 → 併起來還是女
    _people(w, [("壬空", "女"), ("阿壬", "女")])
    assert personnames.ai_gender(w, "壬空") == ("女", "AI 推測")


def test_blank_reason_from_auto_initial_and_auto_for_student():
    w = _new()
    r = epcodes.auto_initial(w)   # 阿明、小美在名冊有性別都配得到；名冊外沒人
    assert r["③"] == 2 and r["留白原因"] == {} and r["留白"] == []
    # ② 選了名冊外、沒性別依據的人 → 留白原因「沒依據」
    got = epcodes.auto_for_student_why(w, "阿誠")
    assert got == {"代號": None, "留白原因": "沒依據"} and epcodes.auto_for_student(w, "阿誠") is None
    # 兩邊判斷不一樣
    _people(w, [("阿玉", "女")])
    _pitch(w, {"學員1": {"hz": 118}})
    _pick(w, "學員1", "阿玉")
    assert epcodes.auto_for_student_why(w, "阿玉") == {"代號": None, "留白原因": "兩邊判斷不一樣"}
    # 名單用完
    _pick(w, "學員1", "阿華")
    _pitch(w, {})
    _people(w, [("阿華", "女")])
    taken = {f"用{i}": c for i, c in enumerate(epcodes.CODE_POOL_F)}
    t = wd.read_json(turns_mod.turns_path(w))
    t["本名代號"] = taken
    wd.write_json(turns_mod.turns_path(w), t)
    assert epcodes.auto_for_student_why(w, "阿華") == {"代號": None, "留白原因": "女名用完"}
    # 本來就有代號：不是留白
    assert epcodes.auto_for_student_why(w, "用0") == {"代號": None, "留白原因": None}
    # auto_initial 在 ③ 留白時也回原因（名冊上的阿玉：人名清單有、性別沒依據；先清空 ② 與已用代號）
    w2 = _new()
    wd.write_json(personnames.people_path(w2), {"人名": [], "模型": "假的"})
    t = wd.read_json(turns_mod.turns_path(w2))
    t["本名代號"] = {f"用{i}": c for i, c in enumerate(epcodes.CODE_POOL_M)}   # 男名用完 → 阿明留白
    wd.write_json(turns_mod.turns_path(w2), t)
    r2 = epcodes.auto_initial(w2)
    assert r2["留白原因"].get("阿明") == "男名用完" and "阿明" in r2["留白"], r2


def test_old_code_pool_not_widened_by_new_english_names():
    """偵測舊英文代號的範圍不能因為新增 Mary、John 等一般英文名而變多；10-02 之前選單上的照舊列。"""
    new_only = {"Mary", "John", "Tony", "Luke", "Sophie", "Layla"}
    assert not (new_only & set(epcodes.OLD_CODE_POOL)), new_only & set(epcodes.OLD_CODE_POOL)
    assert {"Amy", "Anna", "Michael", "Andy", "Paul", "Jack", "Sara", "Max"} <= set(epcodes.OLD_CODE_POOL)
    # 對照仍可建議（舊英文 → 中文）
    assert epcodes.suggest_chinese("John") == "約翰" and epcodes.suggest_chinese("amy") == "艾咪"
    # 這是 main 原本的偵測範圍：現在不能多出任何一個
    main_pool = {"Amy", "Anna", "Bella", "Chloe", "Claire", "Daisy", "Ella", "Emma", "Fiona", "Grace", "Hannah", "Iris", "Ivy",
                 "Jasmine", "Joan", "Julia", "Kate", "Laura", "Lily", "Lucy", "Mia", "Nina", "Olivia", "Rose", "Ruby", "Sara",
                 "Tina", "Vivian", "Wendy", "Zoe", "Adam", "Ben", "Chris", "Daniel", "David", "Eric", "Frank", "Henry", "Ian",
                 "Jack", "Jason", "Kevin", "Leo", "Mark", "Max", "Nick", "Oscar", "Paul", "Ray", "Sam", "Tom", "Victor", "Will",
                 "Michael", "Andy", "Jessie"}
    assert set(epcodes.OLD_CODE_POOL) == main_pool, set(epcodes.OLD_CODE_POOL) ^ main_pool


def test_gender_ctx_reads_files_once_per_call():
    """code_table 每列問性別：名冊與人名清單在一次呼叫裡只讀一次（不跨呼叫快取）。"""
    from bookclub import csvfile
    w = _new()
    real, n = csvfile.read_rows, {"c": 0}

    def counting(path, *a, **k):
        n["c"] += 1
        return real(path, *a, **k)
    csvfile.read_rows = counting
    try:
        ctx: dict = {}
        for who in ("小美", "阿明", "阿華", "阿玉"):
            epcodes.code_gender(w, who, ctx)
        once = n["c"]
        n["c"] = 0
        for who in ("小美", "阿明", "阿華", "阿玉"):
            epcodes.code_gender(w, who)   # 沒傳 ctx：每次重讀（沒有跨呼叫的快取）
        assert once < n["c"], (once, n["c"])
    finally:
        csvfile.read_rows = real


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for fn in tests:
        fn()
        print(f"✓ {fn.__name__}")
    print(f"{len(tests)}/{len(tests)} 通過")
