"""#309 第二批（批次 1127-3）「併回切開前」、上一段是老師不給「併進上一段」：用合成工作區、真的伺服器走一遍。

獨立可跑：.venv/bin/python tests/test_unsplit.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401

import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import test_undo  # noqa: E402  — 共用假工作區＋伺服器（World）；結束時檢查名字排除清單沒被動到

from bookclub import assemble, nameplan, render, review, turns, undo, unsplit  # noqa: E402
from bookclub import workdir as wd  # noqa: E402

World = test_undo.World


def segs(x) -> list[dict]:
    return wd.read_json(turns.turns_path(x.w))["段落"]


def seg(x, tid: str) -> dict:
    return next(t for t in segs(x) if t["id"] == tid)


def split(x, tid: str, between: bool = True) -> list[str]:
    """在第 2 句後面（句子之間）或第 2 句中間（切成三段）切開。"""
    text = seg(x, tid)["校對稿"]
    first = text.index("。") + 1
    second = text.index("。", first) + 1
    at = second if between else first + 4
    return x.post("/api/turns/split", {"id": tid, "at": at})["新段落"]


def back(x, tid: str, ok: bool = True) -> dict:
    """照畫面的做法：先試跑拿要確認的事，再帶著同一份清單併回。"""
    ask = x.post("/api/turns/unsplit", {"id": tid, "試跑": True}, ok=ok)
    if "要確認" not in ask:
        return ask
    return x.post("/api/turns/unsplit", {"id": tid, "確認過": ask["要確認"]}, ok=ok)


def plan(x) -> tuple:
    """第 4 步的處理清單：名字的重念、剪掉、消音、要重念的學員段落。"""
    p = nameplan.compute_plan(x.w)
    dec = review.load_decisions(x.w)
    students = [(t["id"], t["start"], t["end"], t["說話者"], t["校對稿"]) for t in segs(x) if t["說話者"] != "老師"]
    return (p["生成"], p["要人處理"], render.build_decisions(x.w, 0, 180)["刪除"], assemble.local_mutes(dec), students)


def test_split_then_back():
    for between, made_n in ((True, 1), (False, 2)):
        x = World()
        before, before_plan = segs(x), plan(x)
        made = split(x, "T003", between)
        assert len(made) == made_n, made
        for tid in ["T003", *made]:
            assert x.item(f"學員段落:{tid}")["併回"], tid
        assert x.item("學員段落:T003")["併回"]["後段"] is False
        assert x.item(f"學員段落:{made[-1]}")["併回"]["後段"] is True
        ask = x.post("/api/turns/unsplit", {"id": made[-1], "試跑": True})
        assert ask["要確認"] == [] and not ask["老師"], ask
        assert segs(x) != before, "試跑不能動資料"
        back(x, made[-1])
        assert segs(x) == before, (between, "段落跟切之前不同")
        assert plan(x) == before_plan
        assert "併回" not in x.item("學員段落:T003") and not unsplit.valid(x.w)
        x.close()


def test_step5_cards_same_after_back():
    # 第 5 步：切開後那張卡「已改，等重做」，併回之後卡片與狀態跟沒切過一樣
    x = World(step5=True)

    def cards() -> dict:
        with urllib.request.urlopen(x.base + "/api/final") as r:
            return {c["第3步鍵"]: c["狀態"] for c in json.load(r)["卡片"] if c["第3步鍵"]}

    before = cards()
    split(x, "T005")
    assert cards() != before
    back(x, "T005")
    assert cards() == before
    x.close()


def test_front_became_teacher_then_back_from_rear():
    x = World()
    before = segs(x)
    made = split(x, "T003")
    x.post("/api/turns/save", {"id": "T003", "說話者": "老師"})
    it = x.item("改成老師:T003")
    assert it["併回"] == {"後段": False}
    ask = x.post("/api/turns/unsplit", {"id": made[0], "試跑": True})
    assert any("改成老師" in c for c in ask["蓋掉"]) and not ask["老師"], ask
    x.post("/api/turns/unsplit", {"id": made[0]}, ok=False)   # 沒確認過：不做
    x.post("/api/turns/unsplit", {"id": made[0], "確認過": []}, ok=False)
    back(x, made[0])
    assert segs(x) == before and seg(x, "T003")["說話者"] == "學員1"
    x.close()


def test_names_found_after_split_are_collected():
    # 切開後改成老師會補找名字；併回後那張名字卡收掉（細節在 test_collect_names.py）
    x = World()
    made = split(x, "T005")
    assert x.post("/api/turns/save", {"id": "T005", "說話者": "老師"})["補找到的老師名字"]
    ask = x.post("/api/turns/unsplit", {"id": made[0], "試跑": True})
    assert not any("名字卡還在" in c for c in ask["留著"]), ask
    back(x, made[0])
    assert seg(x, "T005")["說話者"] == "學員2"
    assert not [i for i in x.page()["項目"] if i["類型"] == "名字" and 92 <= i["start"] < 112]
    x.close()


def test_original_teacher_warns():
    x = World()
    x.post("/api/turns/save", {"id": "T003", "說話者": "老師"})
    before = segs(x)
    made = split(x, "T003")
    x.post("/api/turns/save", {"id": made[0], "說話者": "學員1"})
    ask = x.post("/api/turns/unsplit", {"id": made[0], "試跑": True})
    assert ask["老師"] and "老師" in ask["要確認"], ask
    x.post("/api/turns/unsplit", {"id": made[0], "確認過": ask["蓋掉"]}, ok=False)
    back(x, made[0])
    assert segs(x) == before
    x.close()


def test_later_changes_are_listed():
    x = World()
    before = segs(x)
    made = split(x, "T003")
    t = seg(x, made[0])
    x.post("/api/turns/save", {"id": made[0], "校對稿": "我先想到另一件事要補充。", "已確認": True, "問老師": True})
    x.post("/api/review/mute", {"start": t["start"] + 1, "end": t["start"] + 2})
    ask = x.post("/api/turns/unsplit", {"id": "T003", "試跑": True})
    text = "；".join(ask["蓋掉"])
    assert "改過字" in text and "按過確認" in text and "問老師" in text, ask
    assert any("消音" in c for c in ask["留著"]), ask
    back(x, "T003")
    assert segs(x) == before
    assert review.load_decisions(x.w)["局部消音"], "另外加的消音不能跟著不見"
    x.close()


def test_split_again():
    x = World()
    before = segs(x)
    first = split(x, "T003")            # 前 2 句｜後面
    after_first = segs(x)
    second = split(x, first[0])         # 後面那段再切一次
    assert len(unsplit.valid(x.w)) == 2
    back(x, second[0])                  # 先併回裡面那一次
    assert segs(x) == after_first
    assert x.post("/api/turns/unsplit", {"id": first[0], "試跑": True})["要確認"] == [], "外層回到再切之前"
    split(x, first[0])
    ask = x.post("/api/turns/unsplit", {"id": "T003", "試跑": True})   # 直接併回外層：全部放回
    assert any("又切開過" in c for c in ask["蓋掉"]), ask
    back(x, "T003")
    assert segs(x) == before and not unsplit.valid(x.w)
    # 切三層、併回中間那一層：外層不能還記著「又切開過」
    a = split(x, "T003")
    one = segs(x)
    b = split(x, a[0])
    text = seg(x, b[0])["校對稿"]
    x.post("/api/turns/split", {"id": b[0], "at": text.index("。") + 1})
    assert len(unsplit.valid(x.w)) == 3
    back(x, b[0])      # b[0] 這張卡最新的是第三層
    back(x, b[0])      # 再按一次：第二層
    assert segs(x) == one
    assert x.post("/api/turns/unsplit", {"id": "T003", "試跑": True})["要確認"] == []
    back(x, "T003")
    assert segs(x) == before
    x.close()


def test_not_offered_when_unsafe():
    # 併進別的段落、代號改過、逐字稿重新分析過、匯入交接包後、沒有句子的半句改成老師
    x = World()
    made = split(x, "T003")
    x.post("/api/turns/merge", {"id": made[0]})            # 自己併回去了
    assert not unsplit.valid(x.w) and "併回" not in x.item("學員段落:T003")
    x.post("/api/turns/unsplit", {"id": "T003"}, ok=False)
    x.close()

    x = World()
    split(x, "T003")
    x.post("/api/turns/namecode", {"本名": "小美", "代號": "Zoe"})
    assert not unsplit.valid(x.w)
    x.close()

    x = World()
    split(x, "T003")
    sp = wd.read_json(wd.speakers_path(x.w))
    sid = seg(x, "T003")["句子"][0]
    next(s for s in sp["sentences"] if s["id"] == sid)["text"] = "重新分析之後的另一句話。"
    wd.write_json(wd.speakers_path(x.w), sp)
    assert not unsplit.valid(x.w)
    x.close()

    x = World()
    made = split(x, "T003")
    unsplit.forget_all(x.w)
    assert "併回" not in x.item(f"學員段落:{made[0]}")
    x.close()

    x = World()
    made = split(x, "T003", between=False)                 # made[0]＝沒有句子的半句
    assert not seg(x, made[0])["句子"]
    assert x.item(f"學員段落:{made[0]}")["沒有句子"]
    x.post("/api/turns/save", {"id": made[0], "說話者": "老師"})
    assert not unsplit.valid(x.w), "那半句整段拿掉了，放不回去"
    x.close()


def test_no_merge_into_teacher():
    x = World()
    assert x.item("學員段落:T003")["上一段是老師"]
    before = segs(x)
    err = x.post("/api/turns/merge", {"id": "T003"}, ok=False)
    assert "老師" in err["error"] and segs(x) == before
    made = split(x, "T003")
    assert not x.item(f"學員段落:{made[0]}")["上一段是老師"]
    x.post("/api/turns/save", {"id": "T003", "說話者": "老師"})      # 改成老師也算
    assert x.item(f"學員段落:{made[0]}")["上一段是老師"]
    x.post("/api/turns/merge", {"id": made[0]}, ok=False)
    x.post("/api/turns/save", {"id": "T003", "說話者": "學員2"})     # 上一段是學員：照舊能併
    x.post("/api/turns/merge", {"id": made[0]})
    assert seg(x, "T003")["說話者"] == "學員2"
    x.close()


def test_undo_records_dropped_and_old_workdir():
    x = World()
    assert not unsplit.path(x.w).exists()
    made = split(x, "T003")
    card = f"學員段落:{made[0]}"
    x.do(card, "改字", "/api/turns/save", {"id": made[0], "校對稿": "換個說法。"})
    assert card in undo.available(x.w)
    back(x, made[0])
    assert card not in undo.available(x.w)
    unsplit.path(x.w).write_text("壞掉的內容", encoding="utf-8")
    x.page()
    x.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"✓ {name}")
