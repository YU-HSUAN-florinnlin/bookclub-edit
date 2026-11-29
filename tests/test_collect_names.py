"""#309 審查「中 1」：學員段落改成老師時自動補找建出來的名字卡，改回學員時收掉。合成工作區、真的伺服器。

獨立可跑：.venv/bin/python tests/test_collect_names.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import test_unsplit  # noqa: E402  — 共用假工作區＋伺服器（World，關閉時檢查名字排除清單跟開頭一樣）

from bookclub import epcodes, nameplan, names, personnames, review, studentnames, turns  # noqa: E402
from bookclub import workdir as wd  # noqa: E402

World, segs, seg, split, back = (getattr(test_unsplit, n) for n in ("World", "segs", "seg", "split", "back"))
CARD = "學員段落:T005"       # 學員2，第一句講到名冊上的「小美」（00_023）
SID = "00_023"


def state(x) -> tuple:
    """第 4 步對名字的處理：老師重念、要人處理、保留原聲學員那邊找到的名字。"""
    p = nameplan.compute_plan(x.w)
    kept = [(c["id"], c["matched_text"]) for c in studentnames.find(x.w, force=True)["candidates"]]
    return p["生成"], p["要人處理"], p["消音"], kept


def cands(x) -> list[dict]:
    return wd.read_json(wd.names_path(x.w))["candidates"]


def name_cards(x) -> set:
    return {i["id"] for i in x.page()["項目"] if i["類型"] == "名字"}


def to_teacher(x, tid: str = "T005") -> dict:
    return x.post("/api/turns/save", {"id": tid, "說話者": "老師"})


def to_student(x, tid: str = "T005", who: str = "學員2") -> dict:
    return x.post("/api/turns/save", {"id": tid, "說話者": who})


def flip(x) -> str:
    """改成老師，回傳自動補找建出來的那張卡的 id。"""
    n = len(cands(x))
    assert to_teacher(x)["補找到的老師名字"] == 1
    cid = str(n + 1)
    assert cid in name_cards(x) and x.item(f"名字:{cid}")["補找卡"]
    return cid


def test_back_to_student_same_plan():
    for kept in (False, True):
        x = World()
        if kept:
            x.post("/api/review/voice", {"學員": "學員2", "聲音": "保留原聲"})
        before, cards = state(x), name_cards(x)
        if kept:
            assert before[3], "保留原聲學員的名字要有處理"
        cid = flip(x)
        assert state(x) != before
        to_student(x)
        assert state(x) == before, kept
        assert name_cards(x) == cards
        assert len(cands(x)) == int(cid), "不能從名字候選檔拿掉"
        assert cid not in [k.split(":")[1] for k in review.item_index(x.w) if k.startswith("名字:")]
        # 再改一次老師：卡片回來，不重複建
        assert to_teacher(x)["補找到的老師名字"] == 0
        assert cid in name_cards(x) and len(cands(x)) == int(cid)
        to_student(x)
        assert state(x) == before
        x.close()


def test_manual_and_original_cards_stay():
    x = World()
    mid = x.post("/api/review/manual", {"類型": "名字", "start": 96.2, "end": 97.0, "代號": "Zoe"})["id"]
    original = name_cards(x)
    assert mid in original
    before = state(x)
    flip(x)
    to_student(x)
    assert state(x) == before and name_cards(x) == original
    assert any(mid in g["候選"] for g in before[0]), "手動新增的照舊處理"
    x.close()


def test_decision_kept_and_dry_run_lists_card():
    x = World()
    before = state(x)
    cid = flip(x)
    assert to_student_dry(x) == [], "沒做過決定：不用問"
    x.post("/api/review/name", {"id": cid, "做法": "直接消音", "已確認": True, "note": "自己編的備註"})
    was = segs(x)
    got = to_student_dry(x)
    assert len(got) == 1 and "老師提到名字" in got[0] and "00:01:3" in got[0] and "直接消音" in got[0], got
    assert "自己編的備註" not in got[0] and "小美" not in got[0], "不寫卡片裡的字"
    assert segs(x) == was, "試跑不能動資料"
    to_student(x)
    assert state(x) == before
    to_teacher(x)
    it = x.item(f"名字:{cid}")
    assert it["做法"] == "直接消音" and it["已確認"], "含原本的決定"
    x.close()


def to_student_dry(x) -> list[str]:
    return x.post("/api/turns/save", {"id": "T005", "說話者": "學員2", "試跑收卡": True})["收掉"]


def test_not_name_follows_cancel_rule():
    # 這張卡自己加的詞：收掉時照「取消不是名字」拿掉，卡片回到未決定（World.close 檢查清單跟開頭一樣）
    x = World()
    cid = flip(x)
    x.post("/api/review/name", {"id": cid, "tags": ["不是名字"], "已確認": True})
    assert test_unsplit.test_undo.CSV.read_bytes() != x.csv
    assert "不是名字" in to_student_dry(x)[0]
    to_student(x)
    left = [r["詞"] for r in names.load_exclusion_list(test_unsplit.test_undo.CSV)]
    assert left == ["阿花"], left          # 只拿掉這張卡自己加的詞
    x.csv = test_unsplit.test_undo.CSV.read_bytes()   # 重寫過一次，換行寫法不同
    to_teacher(x)
    it = x.item(f"名字:{cid}")
    assert not it["tags"] and not it["已確認"], it
    x.close()

    # 清單原本就有的詞（別集加的）：不動，決定照舊
    x = World()
    cid = flip(x)
    csv = test_unsplit.test_undo.CSV
    csv.write_text(csv.read_text(encoding="utf-8") + "小美,不是名字,2026-01-02\n", encoding="utf-8")
    x.csv = csv.read_bytes()
    x.post("/api/review/name", {"id": cid, "tags": ["不是名字"], "已確認": True})
    to_student(x)
    to_teacher(x)
    assert x.item(f"名字:{cid}")["tags"] == ["不是名字"]
    x.close()


def test_other_ways_back():
    # 退回上一步
    x = World()
    before = state(x)
    x.do(CARD, "改說話者", "/api/turns/save", {"id": "T005", "說話者": "老師"})
    cid = str(len(cands(x)))
    x.post("/api/review/name", {"id": cid, "做法": "直接消音"})
    was = segs(x)
    got = x.post("/api/review/undo", {"卡": CARD, "試跑收卡": True})["收掉"]
    assert len(got) == 1 and segs(x) == was, got
    x.post("/api/review/undo", {"卡": CARD})
    assert state(x) == before and cid not in name_cards(x)
    x.close()

    # 併回切開前：確認視窗列出做過決定的那張
    x = World()
    before = state(x)
    made = split(x, "T005")
    cid = flip(x)
    assert x.post("/api/turns/unsplit", {"id": made[0], "試跑": True})["收掉"] == []
    x.post("/api/review/name", {"id": cid, "做法": "直接消音"})
    ask = x.post("/api/turns/unsplit", {"id": made[0], "試跑": True})
    assert len(ask["收掉"]) == 1 and ask["收掉"][0] in ask["要確認"], ask
    assert not any("名字卡還在" in s for s in ask["留著"]), ask
    back(x, made[0])
    assert state(x) == before and cid not in name_cards(x)
    x.close()

    # 併進上一段：改成老師的那一段併進前面的學員段落
    x = World()
    sp = wd.read_json(wd.speakers_path(x.w))
    next(s for s in sp["sentences"] if s["id"] == "00_025")["text"] = "後來阿明也這樣跟我說。"
    wd.write_json(wd.speakers_path(x.w), sp)
    merged = wd.read_json(wd.merged_transcript_path(x.w))
    row = next(s for s in sp["sentences"] if s["id"] == "00_025")
    merged["words"] = sorted([w for w in merged["words"] if not row["start"] <= w["start"] < row["end"]]
                             + test_unsplit.test_undo.fake_workdir._words([row]), key=lambda w: w["start"])
    wd.write_json(wd.merged_transcript_path(x.w), merged)
    made = split(x, "T005")
    before = name_cards(x)
    assert to_teacher(x, made[0])["補找到的老師名字"] == 1
    assert name_cards(x) != before
    x.post("/api/turns/merge", {"id": made[0]})
    assert name_cards(x) == before
    x.close()

    # 用 I／O 把那一段標回學員
    x = World()
    before_cards = name_cards(x)
    flip(x)
    body = {"類型": "學員發言", "start": 92.0, "end": 111.6, "說話者": "學員2"}
    assert x.post("/api/review/manual", {**body, "試跑收卡": True})["收掉"] == []
    x.post("/api/review/manual", body)
    assert name_cards(x) == before_cards
    x.close()


def test_only_the_part_that_went_back():
    x = World()
    made = split(x, "T005")          # T005＝前兩句（有名字）｜後面
    after_split = state(x)
    cid = flip(x)                    # 前段改老師
    to_teacher(x, made[0])
    to_student(x, made[0])           # 只有後段改回學員：前段的名字卡留著
    assert cid in name_cards(x)
    to_student(x)                    # 前段也改回：收掉
    assert state(x) == after_split
    x.close()


def test_never_collect_without_a_matching_record():
    # 舊專案（沒有記）
    x = World()
    cid = flip(x)
    data = wd.read_json(wd.names_path(x.w))
    data["candidates"][-1].pop(names.FLIP_FIELD)
    wd.write_json(wd.names_path(x.w), data)
    to_student(x)
    assert cid in name_cards(x)
    x.close()

    # 重新分析：逐字稿變了
    x = World()
    cid = flip(x)
    sp = wd.read_json(wd.speakers_path(x.w))
    next(s for s in sp["sentences"] if s["id"] == SID)["text"] = "我跟小美一樣，重新分析過的另一句。"
    wd.write_json(wd.speakers_path(x.w), sp)
    to_student(x)
    assert cid in name_cards(x)
    x.close()

    # 原本就是老師的段落：不記
    x = World()
    to_teacher(x)
    n = len(cands(x))
    x.post("/api/turns/reassign", {"ids": ["T005"], "說話者": "老師"})
    assert len(cands(x)) == n
    x.close()


def test_independent_rescan_keeps_card():
    # 句子聲紋本來就判成老師：之後別的補找（名冊加了名字）自己也會掃到 → 不能因為收掉的卡占著位置而漏建
    x = World()
    sp = wd.read_json(wd.speakers_path(x.w))
    next(s for s in sp["sentences"] if s["id"] == SID)["label"] = "老師"
    wd.write_json(wd.speakers_path(x.w), sp)
    cid = flip(x)
    to_student(x)
    assert cid not in name_cards(x)
    assert names.append_candidates(x.w, [SID], "名冊加了名字後補找") == 0
    assert cid in name_cards(x) and len(cands(x)) == int(cid)
    x.close()


def test_collected_card_not_counted_elsewhere():
    x = World()
    cid = flip(x)
    to_student(x)
    x.post("/api/review/voice", {"學員": "學員2", "聲音": "保留原聲"})
    codes = wd.read_json(wd.names_path(x.w))
    codes["candidates"][int(cid) - 1]["canonical"] = "只在收掉那張卡上的人"
    wd.write_json(wd.names_path(x.w), codes)
    assert "只在收掉那張卡上的人" not in epcodes.missing(x.w)
    x.close()


def listed_by_three(x, who: str) -> list[bool]:
    """③、「還沒代號」、代號重複這三處有沒有算進這個本名。"""
    real, epcodes.duplicates = epcodes.duplicates, lambda _w, here: {"here": set(here)}
    try:
        dup = who in review._dup_codes(x.w, {})["here"]
    finally:
        epcodes.duplicates = real
    return [who in epcodes.missing(x.w), any(p["名字"] == who for p in personnames.mentioned(x.w)), dup]


def test_changed_time_decides_the_same_everywhere():
    # 改過時間的卡收不收要看改過的起訖：③、「還沒代號」、代號重複要跟卡片、第 4 步一致
    who = "自己編的本名"
    for into_teacher in (True, False):
        x = World()
        cid = flip(x)
        data = wd.read_json(wd.names_path(x.w))
        c = data["candidates"][int(cid) - 1]
        inside = (c["start"], c["end"])
        c["canonical"], c["代號"] = who, ""
        if not into_teacher:
            c["start"] = 91.2          # 原本伸進前一段老師段落，人把時間改開
        wd.write_json(wd.names_path(x.w), data)
        start, end = (91.2, inside[1]) if into_teacher else inside
        x.post("/api/review/manual", {"類型": "名字", "id": cid, "start": start, "end": end})
        to_student(x)
        assert (cid in name_cards(x)) == into_teacher
        assert listed_by_three(x, who) == [into_teacher] * 3, (into_teacher, listed_by_three(x, who))
        x.close()


def test_remembers_who_before_teacher():
    # 11-29：改成老師記下原本是誰（卡片上「按錯了，改回○○」）；改回學員就拿掉、變回待確認
    x = World()
    x.post("/api/turns/save", {"id": "T005", "已確認": True})
    to_teacher(x)
    assert x.item("改成老師:T005")["改老師前"] == "學員2"
    to_teacher(x)   # 再存一次老師不蓋掉
    assert x.item("改成老師:T005")["改老師前"] == "學員2"
    x.post("/api/turns/save", {"id": "T005", "說話者": "學員2", "已確認": False})
    t = next(t for t in wd.read_json(turns.turns_path(x.w))["段落"] if t["id"] == "T005")
    assert "改老師前" not in t and not t["已確認"], t
    x.post("/api/turns/reassign", {"ids": ["T005"], "說話者": "老師"})
    assert x.item("改成老師:T005")["改老師前"] == "學員2"
    x.close()


def test_person_data_comes_back():
    # 審查必修：整位只有一段又沒代號的學員改成老師再改回，資料要回來；中間「新學員」不能重用他的編號
    data = {"學員": {"學員1": {"代號": None}, "學員2": {"代號": None, "本名未知": True, "秒數": 1.0, "段數": 1}},
            "段落": [{"id": "T1", "說話者": "學員1", "start": 0, "end": 1}, {"id": "T2", "說話者": "學員2", "start": 1, "end": 2}]}
    t = data["段落"][1]
    turns._note_before_teacher(data, t, "老師")
    t["說話者"] = "老師"
    turns._recount_people(data)
    assert "學員2" not in data["學員"] and turns._new_student_name(data) == "學員3", data
    turns._note_before_teacher(data, t, "學員2")
    t["說話者"] = "學員2"
    turns._recount_people(data)
    assert data["學員"]["學員2"]["本名未知"] and data["學員"]["學員2"]["段數"] == 1 and "改老師前" not in t and "改老師前資料" not in t, data


def test_screen_asks_before_collecting():
    # node 直接跑 cards.js：清單上有補找卡才試跑；有要收掉的做過決定的卡就問，按「先不要」不送；試跑不帶退回紀錄
    js = r"""
const fs = require("fs");
const asked = [], sent = []; let answer = false, flagged = false, list = [];
global.uiConfirm = async (o) => { asked.push(o.message); return answer; };
global.uiErrorAlert = () => {};
global.apiPost = async (url, body) => { sent.push([url, body]); return { "收掉": list }; };
eval(fs.readFileSync(process.argv[1], "utf-8") + `
cvUse({ data: () => ({ "項目": [{ "類型": "名字", id: "3", "補找卡": flagged }] }), reload: async () => {}, post: async () => ({}) });
(async () => {
  const body = { id: "T1", "復原卡": "學員段落:T1", "復原動作": "改說話者" };
  const out = [await cvAskCollect("/api/turns/save", body)];
  const quiet = sent.length;
  flagged = true; out.push(await cvAskCollect("/api/turns/save", body));
  list = ["00:01:32 的名字卡（按過確認）"]; out.push(await cvAskCollect("/api/turns/save", body));
  answer = true; out.push(await cvAskCollect("/api/turns/save", body));
  console.log(JSON.stringify({ out, quiet, asked, first: sent[0], merge: cvUnsplitAsk({ "收掉": list }) }));
})();`);
"""
    out = subprocess.run(["node", "-e", js, str(Path(__file__).resolve().parent.parent / "bookclub" / "web" / "cards.js")],
                         capture_output=True, text=True, check=True)
    r = json.loads(out.stdout)
    assert r["out"] == [True, True, False, True] and r["quiet"] == 0 and len(r["asked"]) == 2, r
    assert r["first"][1] == {"id": "T1", "試跑收卡": True}, r
    assert "00:01:32" in r["asked"][0] and "會收掉" in r["merge"], r


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"✓ {name}")
