"""第 3、5 步單張卡的「退回上一步」「這段不要改」「照 AI 建議」（待辦 #309）。

退回上一步：做一個動作之前、之後各看一次第 3 步的四個正本（段落、覆核決定、名字覆核決定、學員名字覆核決定），
把有變的那幾格存進 `修改需求/復原.json`（每張卡只留最近一次）。退回＝把舊值寫回正本。
只有「現在的內容跟做完那一刻一樣」才認得這筆紀錄；之後被別的動作改過、重新分析過、代號改過就丟掉（不顯示按鈕）。
不寫各集共用的 `名字排除清單.csv`；會改到「不是名字／是地名」的動作不留紀錄。"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from datetime import datetime
from pathlib import Path

from bookclub import workdir as wd

UNDO_FILE = "復原.json"
ACTIONS = ("確認", "取消確認", "改做法", "改時間", "改字", "改說話者", "這段不要改", "照 AI 建議")
# 備註類、讀資料時工具自己寫的欄位：不算「有沒有變」，退回時保留現在的值
KEEP_FIELDS = ("note", "備註", "問老師", "問老師備註", "校對秒數")
IGNORE_FIELDS = KEEP_FIELDS + ("更新時間", "涵蓋於", "候選指紋")
NOT_NAME = ("是地名", "不是名字")
REVIEW_DICTS = ("重疊", "刪除建議", "段落外答案")
REVIEW_LISTS = ("刪除段落", "局部消音", "人工重疊", "人工名字")
OVERLAP_HUMAN = ("做法", "排法", "老師文字", "學員文字", "學員說話者", "老師整句改稿", "老師起訖", "學員起訖", "改過的起訖", "已確認")
NAME_HUMAN = ("做法", "改稿", "整句起訖", "選的人", "改過的起訖", "tags")

lock = threading.RLock()   # 伺服器：第 3 步的寫入都拿這把（「看之前 → 做動作 → 看之後 → 存紀錄」整段不被插隊）


def path(workdir: str | Path) -> Path:
    from bookclub import needs

    return needs.needs_dir(workdir) / UNDO_FILE


def card_key(key: str) -> str:
    """改成老師跟學員段落是同一個段落：用同一個鍵。"""
    kind, _, iid = str(key).partition(":")
    return f"{'學員段落' if kind == '改成老師' else kind}:{iid}"


def forget_all(workdir: str | Path) -> None:
    """匯入交接包之後：帶來的、原本的紀錄都不能用。"""
    p = path(workdir)
    if p.is_file():
        p.unlink()


# ---------- 讀寫四個正本 ----------

def _files(workdir: Path) -> dict[str, Path]:
    from bookclub import review, studentnames
    from bookclub import turns as turns_mod

    return {"段落": turns_mod.turns_path(workdir), "覆核決定": review.review_path(workdir),
            "名字覆核決定": review.name_decisions_path(workdir), "學員名字覆核決定": studentnames.decisions_path(workdir)}


def _units(name: str, data: dict) -> dict[tuple, object]:
    """一個正本拆成一格一格：(檔, 區, 鍵) → 值。"""
    out: dict[tuple, object] = {}
    data = data or {}
    if name == "段落":
        for t in data.get("段落") or []:
            out[(name, "段落", t["id"])] = t
        for k, p in (data.get("學員") or {}).items():
            out[(name, "學員", k)] = p
    elif name == "覆核決定":
        for sec in REVIEW_DICTS:
            for k, v in (data.get(sec) or {}).items():
                out[(name, sec, k)] = v
        for sec in REVIEW_LISTS:
            for v in data.get(sec) or []:
                out[(name, sec, str(v.get("id")))] = v
    else:
        for k, v in data.items():
            if k != "_找不到的候選":
                out[(name, "", k)] = v
    return out


def snapshot(workdir: str | Path) -> dict[tuple, object]:
    out: dict[tuple, object] = {}
    for name, p in _files(Path(workdir)).items():
        out.update(_units(name, wd.read_json(p, default=None) or {}))
    return copy.deepcopy(out)


def _bare(v):
    """比對用的樣子：拿掉不算數的欄位；剩下全空的（跟沒有這一格一樣）＝None。"""
    if isinstance(v, dict):
        d = {k: x for k, x in v.items() if k not in IGNORE_FIELDS}
        return d if any(x not in (None, "", [], False) for x in d.values()) else None
    return v


def diff(before: dict, after: dict) -> list[dict]:
    out = []
    for u in sorted(set(before) | set(after)):
        a, b = before.get(u), after.get(u)
        if u[1] == "學員":   # 段數、秒數是算出來的：只記「多了／少了一位」
            if (u in before) == (u in after):
                continue
        elif _bare(a) == _bare(b):
            continue
        out.append({"格": list(u), "前": a, "後": b})
    return out


def code_context(workdir: Path, tdata: dict) -> list:
    """這一集的代號表：變了的話舊紀錄裡的文字可能還是舊代號（「併回切開前」也用）。"""
    from bookclub import personnames

    return [tdata.get("本名代號") or {},
            {k: p["代號"] for k, p in (tdata.get("學員") or {}).items() if p.get("代號")},
            wd.read_json(personnames.decisions_path(workdir), default=None)]


def _context(workdir: Path, key: str, changes: list[dict]) -> str:
    """紀錄對應的分析結果與代號：重新分析、換代號之後就不一樣（舊紀錄不能用）。"""
    from bookclub import review, studentnames
    from bookclub import turns as turns_mod

    kind, _, iid = key.partition(":")
    ctx: dict = {"代號": code_context(workdir, wd.read_json(turns_mod.turns_path(workdir), default={}) or {})}
    if kind == "重疊":
        data = wd.read_json(wd.overlap_path(workdir), default={}) or {}
        ctx["分析"] = next((o for o in data.get("overlaps", []) if review.overlap_id(o) == iid), None)
    elif kind == "刪除段落":
        ctx["分析"] = next((x for x in review.load_cut_suggestions(workdir) if x["id"] == iid), None)
    elif kind == "名字":
        cands = (wd.read_json(wd.names_path(workdir), default=None) or {}).get("candidates", [])
        ids = {iid} | {c["格"][2] for c in changes if c["格"][0] == "名字覆核決定"}
        ctx["分析"] = [[c.get(f) for f in ("matched_text", "start", "end", "代號", "sentence_id")]
                     for i, c in enumerate(cands, start=1) if str(c.get("id") or i) in ids]
    elif kind == "學員名字":
        cands = (wd.read_json(studentnames.cands_path(workdir), default=None) or {}).get("candidates", [])
        ctx["分析"] = next(([c.get(f) for f in ("start", "end", "代號", "學員")] for c in cands if c.get("id") == iid), None)
    return hashlib.sha256(json.dumps(ctx, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _load(workdir: Path) -> dict:
    try:
        data = wd.read_json(path(workdir), default=None) or {}
    except (OSError, ValueError):
        data = {}
    return data.get("卡") or {}


def _save(workdir: Path, cards: dict) -> None:
    if cards or path(workdir).is_file():
        wd.write_json(path(workdir), {"版本": 1, "卡": cards})


def _valid(workdir: Path, key: str, rec: dict, now: dict) -> bool:
    for c in rec.get("格") or []:
        u = tuple(c["格"])
        if u[1] != "學員" and _bare(now.get(u)) != _bare(c.get("後")):
            return False
    return bool(rec.get("格")) and rec.get("情境") == _context(workdir, key, rec["格"])


def prune(workdir: str | Path) -> dict:
    """對不上的紀錄丟掉（不是只藏起來：之後改回同樣的內容也不會又冒出來）。回傳還能用的。"""
    workdir = Path(workdir)
    with lock:
        cards = _load(workdir)
        if not cards:
            return {}
        now = snapshot(workdir)
        keep = {k: r for k, r in cards.items() if _valid(workdir, k, r, now)}
        if len(keep) != len(cards):
            _save(workdir, keep)
        return keep


def available(workdir: str | Path) -> dict[str, str]:
    """現在能退回的卡：{卡鍵: 做了什麼}。只讀（`GET /api/review` 用）。"""
    workdir = Path(workdir)
    cards = _load(workdir)
    if not cards:
        return {}
    now = snapshot(workdir)
    return {k: r["動作"] for k, r in cards.items() if _valid(workdir, k, r, now)}


def _not_name(v) -> bool:
    return any(t in NOT_NAME for t in (v or {}).get("tags", []))


def record(workdir: str | Path, key: str, action: str, group: str | None, before: dict) -> str | None:
    """做完動作之後呼叫。`group` 一樣的兩次呼叫（一顆按鈕送了兩個請求）併成一筆。回傳這張卡現在能退回的動作。"""
    workdir = Path(workdir)
    key = card_key(key)
    if action not in ACTIONS:
        return None
    with lock:
        changes = diff(before, snapshot(workdir))
        cards = _load(workdir)
        if any(c["格"][0] == "名字覆核決定" and _not_name(c["前"]) != _not_name(c["後"]) for c in changes):
            cards.pop(key, None)   # 動到各集共用的排除清單：這張卡舊的紀錄一起作廢
            _save(workdir, cards)
        elif changes:
            old = cards.get(key)
            if old and group and old.get("組") == group:
                merged = {tuple(c["格"]): c for c in old["格"]}
                for c in changes:
                    u = tuple(c["格"])
                    merged[u] = {**c, "前": merged[u]["前"]} if u in merged else c
                changes = list(merged.values())
            cards[key] = {"動作": action, "組": group, "時間": datetime.now().isoformat(timespec="seconds"),
                          "格": changes, "情境": _context(workdir, key, changes)}
            _save(workdir, cards)
        return (prune(workdir).get(key) or {}).get("動作")


def drop(workdir: str | Path, key: str) -> None:
    with lock:
        cards = _load(Path(workdir))
        if cards.pop(card_key(key), None) is not None:
            _save(Path(workdir), cards)


# ---------- 退回 ----------

def _restore_value(current, old):
    """舊值寫回去，備註類欄位保留現在的。"""
    if isinstance(current, dict):
        notes = {k: current[k] for k in KEEP_FIELDS if k in current}
        if old is None:
            return {"tags": [], **notes} if any(notes.get(k) for k in ("note", "備註")) else None
        return {**copy.deepcopy(old), **notes}
    return copy.deepcopy(old)


def _write_back(name: str, data: dict, changes: list[dict]) -> None:
    for c in changes:
        _name, sec, k = c["格"]
        old = c["前"]
        if sec == "學員":
            if old is not None:
                data.setdefault("學員", {}).setdefault(k, copy.deepcopy(old))
        elif sec == "段落" or sec in REVIEW_LISTS:
            lst = data.setdefault(sec, [])
            i = next((i for i, x in enumerate(lst) if str(x.get("id")) == k), None)
            if old is None:
                if i is not None:
                    lst.pop(i)
            elif i is None:
                lst.append(copy.deepcopy(old))
                lst.sort(key=lambda x: x.get("start", 0))
            else:
                moved = lst[i].get("start") != old.get("start")
                lst[i] = _restore_value(lst[i], old)
                if moved:
                    lst.sort(key=lambda x: x.get("start", 0))
        else:
            box = data.setdefault(sec, {}) if sec else data
            v = _restore_value(box.get(k), old)
            if v is None:
                box.pop(k, None)
            else:
                box[k] = v


def undo(workdir: str | Path, key: str, dry_run: bool = False) -> dict:
    """`POST /api/review/undo`：把這張卡上一個動作改掉的格子寫回舊值。
    `dry_run`：只回這樣退回會收掉哪幾張做過決定的名字卡。"""
    from bookclub import needs, review
    from bookclub import turns as turns_mod

    workdir = Path(workdir)
    key = card_key(key)
    with lock:
        rec = prune(workdir).get(key)
        if rec is None:
            raise ValueError("這張卡沒有可以退回的上一步了（之後又改過，或重新分析過）")
        files = _files(workdir)
        if dry_run:
            from bookclub import names

            data = wd.read_json(files["段落"], default={}) or {}
            _write_back("段落", data, [c for c in rec["格"] if c["格"][0] == "段落"])
            return {"ok": True, "收掉": names.collect_preview(workdir, data.get("段落") or [])}
        teacher_again: list[str] = []   # 退回成「老師」的段落裡的句子
        for c in rec["格"]:
            old = c["前"] or {}
            if c["格"][:2] == ["段落", "段落"] and old.get("說話者") == "老師" and (c["後"] or {}).get("說話者") != "老師":
                teacher_again += old.get("句子") or []
        with turns_mod._lock, review._lock:
            for name, p in files.items():
                changes = [c for c in rec["格"] if c["格"][0] == name]
                if not changes:
                    continue
                data = wd.read_json(p, default={}) or {}
                _write_back(name, data, changes)
                if name == "段落":
                    turns_mod._recount_people(data)
                wd.write_json(p, data)
        if teacher_again:   # 跟「改成老師」一樣補找這段裡老師提到的名字（當學員的期間，名冊的補找沒掃到這段）
            from bookclub import names

            try:
                names.append_candidates(workdir, teacher_again, flipped=teacher_again)
            except Exception as exc:  # noqa: BLE001 — 補找失敗不擋退回
                print(f"⚠️ 退回成老師後補找名字失敗：{type(exc).__name__}")
        drop(workdir, key)
        prune(workdir)
    try:   # 第 5 步「已改，等重做」：改回去之後跟這一版一樣的話拿掉
        needs.unmark_edited(workdir, key)
    except Exception as e:  # noqa: BLE001 — 新紀錄出錯不擋退回
        needs.note_error(workdir, "退回上一步", e)
    return {"ok": True, "退回了": rec["動作"]}


# ---------- 這段不要改／照 AI 建議 ----------

def keep_original(workdir: str | Path, key: str) -> dict:
    """`POST /api/review/keep`：剪掉→不剪、消音→不消音、重疊→不用改，直接算已確認。名字、學員段落沒有這個。"""
    from bookclub import review
    from bookclub import turns as turns_mod

    workdir = Path(workdir)
    kind, _, iid = str(key).partition(":")
    if kind == "刪除段落":
        if any(x["id"] == iid for x in review.load_cut_suggestions(workdir)):
            review.decide_cut_suggestion(workdir, iid, "不刪")
        else:
            item = next((x for x in review.load_decisions(workdir)["刪除段落"] if x["id"] == iid), None)
            if item is None:
                raise KeyError(f"找不到這一筆：{iid}")
            review.save_cut(workdir, {"id": iid, "狀態": "還原"})
            source = item.get("來源段落")   # 「確認＝剪掉」來的：那一段改成學員重念，不再建議剪掉
            tdata = wd.read_json(turns_mod.turns_path(workdir), default={}) or {}
            if source and any(t["id"] == source for t in tdata.get("段落", [])):
                turns_mod.save_turn(workdir, source, {"短句保留": True})
    elif kind == "局部消音":
        if not any(x["id"] == iid for x in review.load_decisions(workdir)["局部消音"]):
            raise KeyError(f"找不到這一筆：{iid}")
        review.save_mute(workdir, {"id": iid, "狀態": "還原"})
    elif kind == "重疊":
        review.save_overlap(workdir, iid, {"做法": "不用改", "已確認": True})
    else:
        raise ValueError("只有剪掉、消音、重疊、建議刪除的段落可以按「這段不要改」")
    return {"ok": True}


def _name_ids(workdir: Path, cid: str) -> list[str]:
    """名字卡一張卡的每一筆候選（同一句同代號）。"""
    from bookclub import review

    cands = (wd.read_json(wd.names_path(workdir), default=None) or {}).get("candidates", [])
    if not cands:
        return [cid]
    eff = review.effective_name_candidates(workdir, cands, wd.read_json(review.name_decisions_path(workdir), default={}) or {})
    me = next((c for i, c in enumerate(eff, start=1) if str(c.get("id") or i) == cid), None) or {}
    if me.get("同一張卡") != cid:
        return [cid]
    return [cid] + [k for k in me.get("同一張卡候選") or [] if k != cid]


def back_to_ai(workdir: str | Path, key: str) -> dict:
    """`POST /api/review/ai`：清掉人在這張卡上的決定回預設，直接算已確認（缺資料確認不了的照實回報）。
    只給重疊、建議刪除段落、老師名字、學員名字卡；人工新增的沒有 AI 建議。勾過不是名字／是地名的不做
    （那會牽涉到各集共用的名字排除清單）。"""
    from bookclub import needs, review, studentnames

    workdir = Path(workdir)
    kind, _, iid = str(key).partition(":")
    why = None
    if kind == "刪除段落":
        if not any(x["id"] == iid for x in review.load_cut_suggestions(workdir)):
            raise ValueError("這一筆沒有 AI 建議（人工新增的）")
        with review._lock:
            dec = review.load_decisions(workdir)
            dec["刪除段落"] = [x for x in dec["刪除段落"] if x.get("建議id") != iid]
            dec["刪除建議"].pop(iid, None)
            review._save_decisions(workdir, dec)
        review.decide_cut_suggestion(workdir, iid, "刪除")
    elif kind == "重疊":
        if any(x["id"] == iid for x in review.load_decisions(workdir)["人工重疊"]):
            raise ValueError("這一筆沒有 AI 建議（人工新增的）")
        with review._lock:
            dec = review.load_decisions(workdir)
            d = dec["重疊"].setdefault(iid, {})
            for k in (*OVERLAP_HUMAN, *review.ALIGN_KEYS):
                d.pop(k, None)
            d["更新時間"] = review._now()
            review._save_decisions(workdir, dec)
        item = next((x for x in needs.compute_page(workdir)["項目"] if x["類型"] == "重疊" and x["id"] == iid), None)
        if item is None:
            raise KeyError(f"找不到這一處重疊：{iid}")
        how = item["建議"]["做法"]
        arrange = "照原位置疊著" if how == "兩邊都重生成" else item["建議"].get("排法") or review.OVERLAP_ARRANGE[0]
        try:
            review.save_overlap(workdir, iid, {"做法": how, "排法": arrange, "已確認": True})
        except ValueError as e:
            why = str(e)
    elif kind in ("名字", "學員名字"):
        names = kind == "名字"
        if names and not iid.isdigit():
            raise ValueError("這一筆沒有 AI 建議（人工新增的）")
        p = review.name_decisions_path(workdir) if names else studentnames.decisions_path(workdir)
        ids = _name_ids(workdir, iid) if names else [iid]
        with review._lock:
            decisions = wd.read_json(p, default={}) or {}
            if any(_not_name(decisions.get(k)) for k in ids):
                raise ValueError("標了不是名字或是地名的卡不能用「照 AI 建議」；先在「改做法」把標記拿掉")
            for k in ids:
                d = decisions.get(k)
                if d is None:
                    continue
                for f in (*NAME_HUMAN, *review.ALIGN_KEYS, "已確認"):
                    d.pop(f, None)
                d["tags"] = []
                d["更新時間"] = review._now()
            wd.write_json(p, decisions)
        try:
            if names:
                review.save_name(workdir, iid, {"已確認": True})
            else:
                studentnames.save(workdir, iid, {"已確認": True})
        except ValueError as e:
            why = str(e)
    else:
        raise ValueError("這一種卡沒有「照 AI 建議」")
    return {"ok": True, **({"還缺": why} if why else {})}


# ---------- 卡片上的標示 ----------

def annotate(workdir: str | Path, items: list[dict], restored: list[dict], dec: dict) -> None:
    """每張卡加 `改過`（跟 AI 預設不一樣）、`不改`（原片照樣）、`可回AI`、`退回`（能退回的動作）。就地改。"""
    from bookclub import nameplan, review, studentnames

    workdir = Path(workdir)
    name_dec = wd.read_json(review.name_decisions_path(workdir), default={}) or {}
    stu_dec = wd.read_json(studentnames.decisions_path(workdir), default={}) or {}
    suggestions = {x["id"]: x for x in review.load_cut_suggestions(workdir)}
    can_undo = available(workdir)
    for it in list(items) + list(restored):
        t, iid = it["類型"], str(it["id"])
        changed = bool(it.get("改過"))
        ai = False
        if t == "名字":
            ds = [name_dec.get(k) or {} for k in (it.get("同一張卡候選") or [iid])]
            changed = any(d.get("做法") not in (None, nameplan.WHOLE)
                          or any(d.get(f) for f in NAME_HUMAN if f != "做法") for d in ds)
            ai = changed and not it.get("人工新增") and not it.get("老師整段") and not any(_not_name(d) for d in ds)
        elif t == "學員名字":
            d = stu_dec.get(iid) or {}
            changed = d.get("做法") not in (None, studentnames.MUTE) or bool(d.get("tags"))
            ai = changed and not _not_name(d)
        elif t == "重疊":
            d = (dec.get("重疊") or {}).get(iid) or {}
            changed = any(d.get(f) for f in OVERLAP_HUMAN if f not in ("做法", "排法", "已確認")) \
                or d.get("做法") not in (None, (it.get("建議") or {}).get("做法"))
            ai = changed and not it.get("人工新增")
            it["不改"] = bool(it.get("已確認")) and it.get("做法") == "不用改"
        elif t == "刪除段落":
            it["不改"] = it.get("狀態") == "還原"
            sug = suggestions.get(iid) if it.get("來源") == "建議" else None
            if sug is not None:
                changed = it["不改"] or abs(it["start"] - sug["start"]) > 0.001 or abs(it["end"] - sug["end"]) > 0.001
                ai = changed
            else:
                changed = it["不改"]
        elif t == "局部消音":
            it["不改"] = it.get("狀態") == "還原"
            changed = it["不改"] or it.get("方式") != review.MUTE_WAYS[0]
        elif t == "改成老師":
            changed = True
        it["改過"] = bool(changed)
        it["可回AI"] = bool(ai)
        action = can_undo.get(card_key(f"{t}:{iid}"))
        if action:
            it["退回"] = action
