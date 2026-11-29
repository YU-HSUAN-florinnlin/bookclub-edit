"""#309（批次 1127-2）「退回上一步」「這段不要改」「照 AI 建議」：用合成工作區、真的伺服器走一遍。

每一種「做了 → 退回上一步」之後，第 3 步正本跟做之前一樣；「這段不要改」之後第 4 步的處理清單沒有那一筆；
所有新按鈕都不動各集共用的名字排除清單；沒有紀錄檔的舊工作區打得開。
獨立可跑：.venv/bin/python tests/test_undo.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401

import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fake_workdir  # noqa: E402

from bookclub import assemble, execute, names, needs, proclog, render, review, server, silentedge, turns, undo  # noqa: E402
from bookclub import workdir as wd  # noqa: E402

silentedge.hints = lambda *a, **k: {}          # 讀音軌的提醒跟這裡無關（很慢）
execute.outside_questions = lambda *a, **k: {}
DATA = Path(os.environ["BOOKCLUB_DATA_DIR"])
CSV = DATA / "名字排除清單.csv"


class World:
    def __init__(self, step5: bool = False) -> None:
        root = Path(tempfile.mkdtemp())
        self.w = fake_workdir.make(root)
        if step5:
            fake_workdir.add_step5(root)
        DATA.mkdir(parents=True, exist_ok=True)
        (DATA / "名冊.csv").write_text(fake_workdir.FAKE_ROSTER, encoding="utf-8")
        CSV.write_text("詞,原因,建立日期\n阿花,不是名字,2026-01-01\n", encoding="utf-8")
        self.csv = CSV.read_bytes()
        self.httpd = server.BookclubServer(("127.0.0.1", 0), server.Handler, workdir=self.w, video=None)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.page()

    def close(self) -> None:
        assert CSV.read_bytes() == self.csv, "名字排除清單被動到了"
        self.httpd.shutdown()
        self.httpd.server_close()

    def post(self, path: str, body: dict, ok: bool = True) -> dict:
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            out = json.loads(e.read())
            assert not ok, (path, e.code, out)
            return out

    def do(self, card: str, action: str, path: str, body: dict, group: str | None = None) -> dict:
        return self.post(path, {**body, "復原卡": card, "復原動作": action, **({"復原組": group} if group else {})})

    def page(self) -> dict:
        with urllib.request.urlopen(self.base + "/api/review") as r:
            return json.loads(r.read())

    def item(self, card: str) -> dict:
        p = self.page()
        return next(x for x in p["項目"] + p["已還原"] if f"{x['類型']}:{x['id']}" == card)

    def state(self) -> dict:
        """第 3 步正本裡跟決定有關的內容（拿掉時間戳記、讀資料時工具自己寫的欄位、算出來的人數統計）。"""
        out = {}
        for u, v in undo.snapshot(self.w).items():
            if u[1] == "學員":
                out[u] = v.get("段數")
            elif undo._bare(v) is not None:
                out[u] = undo._bare(v)
        return out

    def roundtrip(self, card: str, action: str, *calls: tuple[str, dict]) -> None:
        """做（一或兩個請求）→ 卡上有「退回上一步」→ 退回 → 跟做之前一樣。"""
        before = self.state()
        for path, body in calls:
            self.do(card, action, path, body, group="g1" if len(calls) > 1 else None)
        assert self.state() != before, (card, action, "什麼都沒變")
        assert undo.available(self.w).get(undo.card_key(card)) == action, (card, action, undo.available(self.w))
        self.post("/api/review/undo", {"卡": card})
        after = self.state()
        diff = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        assert not diff, (card, action, diff)
        assert undo.card_key(card) not in undo.available(self.w), (card, action, "退回之後紀錄還在")


def test_turn_actions():
    x = World()
    card = "學員段落:T003"
    text = x.item(card)["建議稿"]
    x.roundtrip(card, "確認", ("/api/turns/save", {"id": "T003", "校對稿": text, "已確認": True}))
    x.do(card, "確認", "/api/turns/save", {"id": "T003", "已確認": True})
    x.roundtrip(card, "取消確認", ("/api/turns/save", {"id": "T003", "已確認": False}))
    x.roundtrip(card, "改字", ("/api/turns/save", {"id": "T003", "校對稿": "我先想到另一件事要補充。"}))
    x.roundtrip(card, "改說話者", ("/api/turns/save", {"id": "T003", "校對稿": "換個說法。"}),
                ("/api/turns/save", {"id": "T003", "說話者": "新學員"}))
    x.roundtrip(card, "改做法", ("/api/turns/save", {"id": "T003", "短句保留": True}))
    t = x.item(card)
    x.roundtrip(card, "改時間", ("/api/review/manual", {"類型": "學員發言", "id": "T003", "start": t["start"] + 6,
                                                     "end": t["end"] + 6}))
    x.close()


def test_edit_then_confirm_one_step():
    """11-29：改完字接著按「確認」（同一組）退回時，字回到改之前、也回到未確認。"""
    w = World()
    card = "學員段落:T003"
    get = lambda: next(t for t in wd.read_json(turns.turns_path(w.w))["段落"] if t["id"] == "T003")
    before = get()
    w.do(card, "改字", "/api/turns/save", {"id": "T003", "校對稿": "自編的改字"}, "g1")
    w.do(card, "確認", "/api/turns/save", {"id": "T003", "校對稿": "自編的改字", "已確認": True}, "g1")
    assert get()["校對稿"] == "自編的改字" and get()["已確認"]
    w.post("/api/review/undo", {"卡": card})
    after = get()
    assert (after["校對稿"], after["已確認"]) == (before["校對稿"], before["已確認"]), (before, after)
    w.close()


def test_cut_this_turn_and_keep():
    """學員段落「確認＝剪掉」可以退回；剪掉卡按「這段不要改」後第 4 步不剪，退回後又剪。"""
    x = World()
    card = "學員段落:T005"
    t = x.item(card)
    x.roundtrip(card, "確認", ("/api/review/cut", {"start": t["start"], "end": t["end"], "來源段落": "T005"}))
    x.do(card, "確認", "/api/review/cut", {"start": t["start"], "end": t["end"], "來源段落": "T005"})
    cut = next(c for c in review.load_decisions(x.w)["刪除段落"] if c.get("來源段落") == "T005")
    key = f"刪除段落:{cut['id']}"
    x.roundtrip(key, "這段不要改", ("/api/review/keep", {"卡": key}))
    x.do(key, "這段不要改", "/api/review/keep", {"卡": key})
    assert not [c for c in render.build_decisions(x.w, 0, 180)["刪除"] if abs(c[0] - cut["start"]) < 0.1], "第 4 步還是剪了"
    it = x.item(key)
    assert it["不改"] and it["改過"] and it["狀態"] == "還原"
    x.close()


def test_suggested_cut():
    x = World()
    key = "刪除段落:S2"
    x.roundtrip(key, "這段不要改", ("/api/review/keep", {"卡": key}))
    x.do(key, "這段不要改", "/api/review/keep", {"卡": key})
    assert x.item(key)["不改"] and x.item(key)["可回AI"]
    assert not [c for c in render.build_decisions(x.w, 0, 180)["刪除"] if c[0] > 170]
    x.roundtrip(key, "照 AI 建議", ("/api/review/ai", {"卡": key}))
    x.do(key, "照 AI 建議", "/api/review/ai", {"卡": key})
    it = x.item(key)
    assert it["決定"] == "刪除" and it["已確認"] and not it["改過"]
    x.roundtrip(key, "改時間", ("/api/review/manual", {"類型": "刪除段落", "id": "S2", "start": 173.0, "end": 179.0}))
    x.do(key, "改時間", "/api/review/manual", {"類型": "刪除段落", "id": "S2", "start": 173.0, "end": 179.0})
    x.roundtrip(key, "照 AI 建議", ("/api/review/ai", {"卡": key}))
    x.do(key, "照 AI 建議", "/api/review/ai", {"卡": key})
    assert abs(x.item(key)["start"] - 172.0) < 0.01
    x.close()


def test_manual_cut_and_mute():
    x = World()
    d = x.post("/api/review/manual", {"類型": "刪除段落", "start": 12.0, "end": 15.0})["id"]
    m = x.post("/api/review/manual", {"類型": "局部消音", "start": 24.0, "end": 25.0})["id"]
    for key in (f"刪除段落:{d}", f"局部消音:{m}"):
        x.roundtrip(key, "這段不要改", ("/api/review/keep", {"卡": key}))
        kind, iid = key.split(":")
        x.roundtrip(key, "改時間", ("/api/review/manual", {"類型": kind, "id": iid, "start": 13.0 if kind == "刪除段落" else 26.0,
                                                        "end": 16.0 if kind == "刪除段落" else 27.0}))
        x.post("/api/review/ai", {"卡": key}, ok=False)   # 人工新增沒有 AI 建議
    x.roundtrip(f"局部消音:{m}", "改做法", ("/api/review/mute", {"id": m, "方式": "霧化"}))
    for key in (f"刪除段落:{d}", f"局部消音:{m}"):
        x.do(key, "這段不要改", "/api/review/keep", {"卡": key})
    dec = review.load_decisions(x.w)
    assert not assemble.local_mutes(dec)
    assert not [c for c in render.build_decisions(x.w, 0, 180)["刪除"] if 11 < c[0] < 17]
    p = x.page()   # 後端照舊分開放：第 4、5 步的清單不含還原的
    assert {i["id"] for i in p["已還原"]} == {d, m}
    x.close()


def test_name_actions():
    x = World()
    key = "名字:2"
    x.roundtrip(key, "確認", ("/api/review/name", {"id": "2", "做法": "整句換掉", "已確認": True}))
    x.roundtrip(key, "改做法", ("/api/review/name", {"id": "2", "做法": "直接消音"}))
    x.roundtrip(key, "改字", ("/api/review/name", {"id": "2", "改稿": "Tom上次也有提到這本書。"}))
    it = x.item(key)
    x.roundtrip(key, "改時間", ("/api/review/name", {"id": "2", "整句起訖": [it["整句"]["start"], it["整句"]["end"] + 2]}))
    x.roundtrip(key, "改時間", ("/api/review/manual", {"類型": "名字", "id": "2", "start": 119.5, "end": 121.0}))
    x.do(key, "改做法", "/api/review/name", {"id": "2", "做法": "直接消音"})
    assert x.item(key)["可回AI"]
    x.roundtrip(key, "照 AI 建議", ("/api/review/ai", {"卡": key}))
    x.do(key, "照 AI 建議", "/api/review/ai", {"卡": key})
    it = x.item(key)
    assert it["做法"] == "整句換掉" and it["已確認"] and not it["改過"]
    x.close()


def test_not_name_never_recorded_or_reverted():
    """勾「不是名字」會寫共用清單：不留退回紀錄、舊的作廢、不放「照 AI 建議」。"""
    x = World()
    key = "名字:1"
    x.do(key, "改做法", "/api/review/name", {"id": "1", "做法": "直接消音"})
    assert x.item(key).get("退回")
    x.do(key, "改做法", "/api/review/name", {"id": "1", "tags": ["不是名字"]})
    it = x.item(key)
    assert not it.get("退回") and not it["可回AI"]
    x.post("/api/review/undo", {"卡": key}, ok=False)
    x.post("/api/review/ai", {"卡": key}, ok=False)
    assert "小美" in CSV.read_text(encoding="utf-8")   # 這是原本「不是名字」寫的，不是新按鈕
    x.csv = CSV.read_bytes()
    x.close()


def test_overlap_actions():
    x = World()
    key = "重疊:O69.60"
    sug = x.item(key)["建議"]["做法"]
    other = "只留老師原聲學員消音" if sug != "只留老師原聲學員消音" else "只留老師"
    x.roundtrip(key, "改做法", ("/api/review/overlap", {"id": "O69.60", "做法": other}))
    x.roundtrip(key, "改字", ("/api/review/overlap", {"id": "O69.60", "學員文字": "好的"}))
    x.roundtrip(key, "改時間", ("/api/review/manual", {"類型": "重疊", "id": "O69.60", "start": 69.0, "end": 70.5}))
    x.roundtrip(key, "確認", ("/api/review/overlap", {"id": "O69.60", "做法": other, "已確認": True}))
    x.roundtrip(key, "這段不要改", ("/api/review/keep", {"卡": key}))
    x.do(key, "這段不要改", "/api/review/keep", {"卡": key})
    it = x.item(key)
    assert it["不改"] and it["已確認"]
    assert next(c for c in review.overlap_choices(x.w) if c["id"] == "O69.60")["做法"] == "不用改"
    x.do(key, "改字", "/api/review/overlap", {"id": "O69.60", "老師文字": "嗯"})
    r = x.do(key, "照 AI 建議", "/api/review/ai", {"卡": key})
    d = review.load_decisions(x.w)["重疊"]["O69.60"]
    assert "老師文字" not in d and (d.get("已確認") or r.get("還缺")) and d["做法"] == (sug if d.get("已確認") else d["做法"])
    x.post("/api/review/undo", {"卡": key})
    assert review.load_decisions(x.w)["重疊"]["O69.60"]["老師文字"] == "嗯"
    x.close()


def test_student_name_actions():
    x = World()
    x.post("/api/review/voice", {"學員": "學員2", "聲音": "保留原聲"})
    stu = [i for i in x.page()["項目"] if i["類型"] == "學員名字"]
    assert stu, "假資料裡應該有保留原聲學員講到的名字"
    sid = stu[0]["id"]
    key = f"學員名字:{sid}"
    x.roundtrip(key, "改做法", ("/api/review/stuname", {"id": sid, "做法": "換成代號"}))
    x.roundtrip(key, "確認", ("/api/review/stuname", {"id": sid, "做法": "直接消音", "已確認": True}))
    x.do(key, "改做法", "/api/review/stuname", {"id": sid, "做法": "換成代號"})
    x.roundtrip(key, "照 AI 建議", ("/api/review/ai", {"卡": key}))
    x.close()


def test_stale_records_hidden():
    """切開、代號改了、之後別處改到同一張、匯入交接包：舊紀錄不再提供，也不會又冒出來。"""
    x = World()
    card = "學員段落:T003"
    x.do(card, "改字", "/api/turns/save", {"id": "T003", "校對稿": "第一版。"})
    x.do(card, "改字", "/api/turns/save", {"id": "T003", "問老師": True})   # 只改備註：紀錄還在
    assert x.item(card).get("退回") == "改字"
    x.post("/api/turns/save", {"id": "T003", "校對稿": "別處改的。"})
    x.post("/api/turns/save", {"id": "T003", "校對稿": "第一版。"})
    assert "退回" not in x.item(card)
    x.do(card, "改字", "/api/turns/save", {"id": "T003", "校對稿": "第二版 abc。"})
    x.post("/api/turns/split", {"id": "T003", "at": 4})
    assert "退回" not in x.item(card)
    x.do("名字:2", "改做法", "/api/review/name", {"id": "2", "做法": "直接消音"})
    x.post("/api/turns/person", {"學員": "學員2", "代號": "Ben"})
    assert "退回" not in x.item("名字:2")
    x.do("名字:2", "改做法", "/api/review/name", {"id": "2", "做法": "整句換掉"})
    undo.forget_all(x.w)
    assert not undo.path(x.w).exists() and "退回" not in x.item("名字:2")
    x.close()


def test_built_cut_then_keep_shows_in_step5():
    """成品裡剪掉了、改成不要改 → 第 5 步列為要重做；組成沒剪的新版之後又退回成要剪 → 一樣要重做。"""
    x = World(step5=True)
    key = "刪除段落:S1"

    def redo() -> set:
        needs.sync_cards(x.w)
        return {r["第3步鍵"] for r in needs.redo_list(x.w)}

    def card() -> dict:
        with urllib.request.urlopen(x.base + "/api/final") as r:
            return next((c for c in json.loads(r.read())["卡片"] if c.get("第3步鍵") == key), None)

    assert key not in redo()
    x.do(key, "這段不要改", "/api/review/keep", {"卡": key})
    assert key in redo()
    c = card()
    assert c["狀態"] == "已改，等重做" and not c["刪掉了"] and not c["不能修改"], c
    x.post("/api/review/undo", {"卡": key})
    assert key not in redo() and card()["狀態"] != "已改，等重做"

    x.do(key, "這段不要改", "/api/review/keep", {"卡": key})
    needs.sync_cards(x.w)
    log = proclog.load(x.w)   # 假裝重新組裝過一版（沒剪這一段）
    log["紀錄"] = [r for r in log["紀錄"] if not (r["原片"][0] < 3.6 and r["類型"] != "停格")]
    log["產生時間"] = "2099-01-01T00:00:00"
    log.pop("版本號", None)
    st = needs.load(x.w)
    needs.build_version(st, x.w, log, needs._index(x.w), "2099-01-01T00:00:01")
    needs.save(x.w, st)
    st = needs.load(x.w)
    assert key not in {r["第3步鍵"] for r in needs.redo_cards(st)}
    x.post("/api/review/undo", {"卡": key})
    needs.sync_cards(x.w)
    assert key in {r["第3步鍵"] for r in needs.redo_cards(needs.load(x.w))}
    x.close()


def test_other_write_waits_for_card_write():
    """審查 M1：改這張卡的途中，另一個請求（切開別段，不帶 `復原卡`）要排隊，不能算進這張卡的紀錄。"""
    x = World()
    real, late = turns.save_turn, []

    def split_other():
        text = next(t for t in wd.read_json(turns.turns_path(x.w))["段落"] if t["id"] == "T005")["校對稿"]
        x.post("/api/turns/split", {"id": "T005", "at": text.index("。") + 1})

    def slow_save(workdir, tid, fields):   # 「看之前」拍完、還沒寫：這時候另一個請求進來
        th = threading.Thread(target=split_other)
        th.start()
        th.join(1.0)
        late.append((th, th.is_alive()))
        return real(workdir, tid, fields)

    turns.save_turn = slow_save
    try:
        x.do("學員段落:T003", "改字", "/api/turns/save", {"id": "T003", "校對稿": "我先想到另一件事要補充。"})
    finally:
        turns.save_turn = real
    th, waited = late[0]
    th.join(10)
    assert not th.is_alive(), "切開沒做完（鎖卡住了）"
    assert waited, "切開插進了改字的中間"
    ids = lambda: [t["id"] for t in wd.read_json(turns.turns_path(x.w))["段落"] if t["id"].startswith("T005")]
    split = ids()
    assert len(split) > 1, split
    rec = json.loads(undo.path(x.w).read_text(encoding="utf-8"))["卡"]["學員段落:T003"]
    assert not [c["格"] for c in rec["格"] if c["格"][2].startswith("T005")], rec["格"]
    x.post("/api/review/undo", {"卡": "學員段落:T003"})
    assert ids() == split, "退回改字把別段的切開抹掉了"
    x.close()


def test_undo_back_to_teacher_rescans_names():
    """審查 L1：退回成「老師」時比照改成老師補找名字（當學員的期間，名冊補找掃不到這段）。"""
    x = World()
    x.post("/api/turns/save", {"id": "T005", "說話者": "老師"})
    x.do("改成老師:T005", "改說話者", "/api/turns/save", {"id": "T005", "說話者": "學員2"})
    sents = next(t for t in wd.read_json(turns.turns_path(x.w))["段落"] if t["id"] == "T005")["句子"]
    got, real = [], names.append_candidates
    names.append_candidates = lambda w, ids, *a, **k: got.append(list(ids)) or 0
    try:
        x.post("/api/review/undo", {"卡": "學員段落:T005"})
        assert got == [sents], got
        x.do("學員段落:T003", "改字", "/api/turns/save", {"id": "T003", "校對稿": "換個說法。"})
        x.post("/api/review/undo", {"卡": "學員段落:T003"})
        assert got == [sents], "沒有退回成老師的不用補找"
    finally:
        names.append_candidates = real
    x.close()


def test_keep_asks_first_and_undo_button_once():
    """審查 L2、L3（node 直接跑 cards.js 的函式）：三種卡按「這段不要改」都先問、按取消不送；退回按鈕只送一次。"""
    js = r"""
const fs = require("fs");
const asked = [], sent = []; let answer = false, click = null;
global.uiConfirm = async (o) => { asked.push(o); return answer; };
global.uiErrorAlert = () => {};
global.apiPost = async (url) => { sent.push(url); return {}; };
global.document = { getElementById: () => ({ addEventListener: (_, f) => { click = f; } }) };
eval(fs.readFileSync(process.argv[1], "utf-8") + `
rvKey = (x) => x["類型"] + ":" + x.id;
cvUse({ data: () => ({ "項目": [{ "類型": "學員段落", id: "T1" }] }), reload: async () => {}, post: async (u) => { sent.push(u); return {}; } });
(async () => {
  const cards = [{ "類型": "局部消音", id: "M" }, { "類型": "刪除段落", id: "C" }, { "類型": "刪除段落", id: "D", "來源段落": "T1" }, { "類型": "重疊", id: "O" }];
  for (const it of cards) await cvKeep(it);
  const refused = sent.length;
  answer = true; await cvKeep(cards[0]);
  const kept = sent.slice();
  sent.length = 0;
  cvBindUndo(cards[0]);
  const btn = { id: "rv-undo-go", disabled: false };
  click({ target: btn }); click({ target: btn });
  console.log(JSON.stringify({ asked: asked.map((o) => o.message), refused, kept, undo: sent, disabled: btn.disabled }));
})();`);
"""
    out = subprocess.run(["node", "-e", js, str(Path(__file__).resolve().parent.parent / "bookclub" / "web" / "cards.js")],
                         capture_output=True, text=True, check=True)
    r = json.loads(out.stdout)
    mute, cut, from_turn, overlap = r["asked"][:4]
    assert "聲音會留在成品" in mute and "聲音和畫面會留在成品" in cut, r
    assert "畫面會留在成品" in from_turn and "學員重念" in from_turn and "原聲會留在成品" in overlap, r
    assert r["refused"] == 0 and r["kept"] == ["/api/review/keep"], r
    assert r["undo"] == ["/api/review/undo"] and r["disabled"], r


def test_old_workdir_without_file():
    x = World()
    assert not undo.path(x.w).exists()
    p = x.page()
    assert not any("退回" in i for i in p["項目"])
    x.post("/api/review/undo", {"卡": "學員段落:T003"}, ok=False)
    x.post("/api/review/keep", {"卡": "名字:2"}, ok=False)
    x.post("/api/review/keep", {"卡": "學員段落:T003"}, ok=False)
    wd.write_json(undo.path(x.w), {"版本": 1, "卡": {}})
    x.page()
    undo.path(x.w).write_text("壞掉的內容", encoding="utf-8")
    x.page()
    x.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"✓ {name}")
