"""切開之後「併回切開前」（待辦 #309 第二批）。

切開時把切之前的整段（起訖、說話者、句子、句尾切點、文字、確認狀態）與切出了哪幾段記在 `修改需求/切開.json`，
併回＝把那一段整份放回、移除切出來的段落。不靠編號字尾推斷。

只有放得回去才認得這筆紀錄（`_valid`）：切出來的段落都還在、前後相連、句子與原文沒被搬進搬出、沒伸出原本的範圍，
逐字稿與代號跟切開時一樣。之後改字、改說話者、改時間、再切等放得回去的改動，併回前列出來讓人確認（`changes`）。
併回只動段落檔：另外加的剪掉、消音、重念是清單上自己的一筆，不跟著取消；改成老師才補找到的名字卡跟著那一段回到
學員而收掉（`names.collected`，做過決定的列在 `收掉`）。
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime
from pathlib import Path

from bookclub import undo
from bookclub import workdir as wd

SPLIT_FILE = "切開.json"
SLACK = 0.05
GONE = "這一段已經沒辦法併回切開前（之後分段又動過、重新分析過，或代號改過）"
CHANGED = "這幾段在你看過之後又改過了，請再按一次「併回切開前」"
DECISION_NAMES = {"刪除段落": "剪掉", "局部消音": "消音", "人工重疊": "重疊", "人工名字": "名字或老師重念"}


def path(workdir: str | Path) -> Path:
    from bookclub import needs

    return needs.needs_dir(workdir) / SPLIT_FILE


def forget_all(workdir: str | Path) -> None:
    """匯入交接包之後：帶來的、原本的紀錄都不能用。"""
    p = path(workdir)
    if p.is_file():
        p.unlink()


def _load(workdir: Path) -> list[dict]:
    try:
        data = wd.read_json(path(workdir), default=None) or {}
    except (OSError, ValueError):
        data = {}
    return data.get("紀錄") or []


def _save(workdir: Path, records: list[dict]) -> None:
    if records or path(workdir).is_file():
        wd.write_json(path(workdir), {"版本": 1, "紀錄": records})


def _turns(workdir: Path) -> dict:
    from bookclub import turns as turns_mod

    return wd.read_json(turns_mod.turns_path(workdir), default={}) or {}


def _context(workdir: Path, tdata: dict, sentence_ids: list[str]) -> str:
    """切開時的逐字稿與代號：重新分析、換代號之後就不一樣（放回舊文字會念到舊代號）。"""
    want = set(sentence_ids)
    sents = (wd.read_json(wd.speakers_path(workdir), default={}) or {}).get("sentences", [])
    ctx = {"代號": undo.code_context(workdir, tdata),
           "句子": [[s.get("id"), s.get("text"), s.get("start"), s.get("end")] for s in sents if s.get("id") in want]}
    return hashlib.sha256(json.dumps(ctx, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _overlapping(turns: list[dict], mine: set[str], a: float, b: float) -> list[str]:
    return sorted(t["id"] for t in turns if t["id"] not in mine and min(t["end"], b) - max(t["start"], a) > SLACK)


def _decisions(workdir: Path) -> dict[str, tuple[str, float, float]]:
    """人另外加的剪掉、消音、重疊、名字（還原掉的不算）：{id: (哪一種, 起, 訖)}。"""
    from bookclub import review

    dec = review.load_decisions(workdir)
    return {str(x["id"]): (label, float(x.get("start", 0)), float(x.get("end", 0)))
            for key, label in DECISION_NAMES.items() for x in dec.get(key) or [] if x.get("狀態") != "還原"}


def _name_cands(workdir: Path) -> list[dict]:
    return (wd.read_json(wd.names_path(workdir), default=None) or {}).get("candidates", [])


def _valid(workdir: Path, rec: dict, tdata: dict) -> bool:
    ts = tdata.get("段落") or []
    index = {t["id"]: i for i, t in enumerate(ts)}
    ids, snaps, orig = rec.get("片") or [], rec.get("段") or {}, rec.get("原段") or {}
    if not ids or any(i not in index or i not in snaps for i in ids):
        return False
    at = [index[i] for i in ids]
    if at != list(range(at[0], at[0] + len(ids))):
        return False
    pieces = [ts[i] for i in at]
    for field in ("句子", "原文"):   # 句子、原文沒有被搬進搬出
        now = [x for t in pieces for x in (t.get(field) or [])]
        then = [x for i in ids for x in (snaps[i].get(field) or [])]
        if now != then:
            return False
    mine, sents = set(ids), set(orig.get("句子") or [])
    if any(sents & set(t.get("句子") or []) for t in ts if t["id"] not in mine):
        return False
    a, b = orig["start"], orig["end"]
    if min(t["start"] for t in pieces) < a - SLACK or max(t["end"] for t in pieces) > b + SLACK:
        return False
    if set(_overlapping(ts, mine, a, b)) - set(rec.get("原本就重疊") or []):
        return False
    return rec.get("情境") == _context(workdir, tdata, orig.get("句子") or [])


def valid(workdir: str | Path, tdata: dict | None = None) -> list[dict]:
    """現在還放得回去的紀錄（舊到新）。只讀。"""
    workdir = Path(workdir)
    records = _load(workdir)
    if not records:
        return []
    tdata = tdata if tdata is not None else _turns(workdir)
    return [r for r in records if _valid(workdir, r, tdata)]


def prune(workdir: str | Path) -> list[dict]:
    """放不回去的紀錄丟掉（之後改回同樣的內容也不會又冒出來）。"""
    workdir = Path(workdir)
    with undo.lock:
        records = _load(workdir)
        if not records:
            return []
        keep = valid(workdir)
        if len(keep) != len(records):
            _save(workdir, keep)
        return keep


def _find(records: list[dict], tid: str) -> dict | None:
    return next((r for r in reversed(records) if tid in r["片"]), None)


def _piece_changes(cur: dict, snap: dict) -> list[str]:
    out = []
    if (cur.get("校對稿") or "") != (snap.get("校對稿") or ""):
        out.append("改過字")
    if cur.get("說話者") != snap.get("說話者"):
        out.append("改成老師" if cur.get("說話者") == "老師" else "改過說話者")
    if any(abs(cur[k] - snap[k]) > 0.001 for k in ("start", "end")):
        out.append("改過時間")
    if cur.get("已確認") and not snap.get("已確認"):
        out.append("按過確認")
    if bool(cur.get("短句保留")) != bool(snap.get("短句保留")):
        out.append("改過這段短句要不要剪")
    if any((cur.get(k) or "") != (snap.get(k) or "") for k in ("問老師", "問老師備註")):
        out.append("「問老師」的註記")
    return out


def _label(t: dict, what: str) -> str:
    return f"{wd.fmt_time(t['start'])} 開始的那一段：{what}"


def note(workdir: str | Path, before: list[dict], orig: dict, person: dict | None, made: list[str]) -> None:
    """切開存好之後呼叫。`before` 是切開前就放得回去的紀錄、`orig` 是切之前的那一段、`made` 是新切出的段落 id。
    切的是上一次切出來的段落：外層紀錄把新段落一起收進去（之後在外層併回，會先列出「又切開過」）。"""
    workdir = Path(workdir)
    with undo.lock:
        tdata = _turns(workdir)
        ts = tdata.get("段落") or []
        now = {t["id"]: t for t in ts}
        tid = orig["id"]
        ids = [tid, *made]
        number = 1 + max([r.get("號", 0) for r in before] or [0])
        for r in before:
            if tid not in r["片"]:
                continue
            was = r["段"][tid]
            r.setdefault("再切前", {})[str(number)] = {
                "快照": was, "改過": [_label(orig, x) for x in _piece_changes(orig, was)]}
            k = r["片"].index(tid)
            r["片"][k + 1:k + 1] = made
            r["段"].update({i: copy.deepcopy(now[i]) for i in ids})
        a, b = orig["start"], orig["end"]
        rec = {"號": number, "時間": datetime.now().isoformat(timespec="seconds"), "原段": orig, "原學員": person,
               "片": ids, "段": {i: copy.deepcopy(now[i]) for i in ids},
               "原本就重疊": _overlapping(ts, set(ids), a, b), "決定": sorted(_decisions(workdir)),
               "名字候選數": len(_name_cands(workdir)),   # 之後補找到的名字只會加在最後面
               "情境": _context(workdir, tdata, orig.get("句子") or [])}
        _save(workdir, [*before, rec])
        prune(workdir)


def _merged_turns(rec: dict, ts: list[dict]) -> list[dict]:
    """併回之後的段落（不改傳進來的）。"""
    at = next(i for i, t in enumerate(ts) if t["id"] == rec["片"][0])
    return ts[:at] + [copy.deepcopy(rec["原段"])] + ts[at + len(set(rec["片"])):]


def changes(workdir: Path, rec: dict, tdata: dict) -> dict:
    """併回之前要給人看的：`蓋掉`＝切開之後的改動（併回就沒了）；`留著`＝另外加的、不會跟著取消的；
    `收掉`＝做過決定、併回後會收掉的名字卡。"""
    from bookclub import names, review

    now = {t["id"]: t for t in tdata.get("段落") or []}
    lost = [x for r in (rec.get("再切前") or {}).values() for x in r["改過"]]
    lost += [_label(now[i], x) for i in rec["片"] for x in _piece_changes(now[i], rec["段"][i])]
    if rec.get("再切前"):
        lost.append("切出來的段落又切開過：後來切的也一起併回")
    a, b = rec["原段"]["start"], rec["原段"]["end"]
    kept = [f"{wd.fmt_time(s)}–{wd.fmt_time(e)} 另外加的「{label}」"
            for i, (label, s, e) in _decisions(workdir).items()
            if i not in set(rec.get("決定") or []) and min(e, b) - max(s, a) > 0]
    sents = set(rec["原段"].get("句子") or [])
    cands = _name_cands(workdir)
    after = _merged_turns(rec, tdata.get("段落") or [])
    gone = names.collected(workdir, cands, wd.read_json(review.name_decisions_path(workdir), default={}) or {}, after)
    added = [i for i, c in enumerate(cands, start=1)
             if i > rec.get("名字候選數", 0) and c.get("sentence_id") in sents and i not in gone]
    if added and rec.get("名字候選數") is not None:   # 切開後別的補找加的：併回不會拿掉，第 4 步照那張卡處理
        kept.append(f"切開之後補找到的 {len(added)} 處「老師提到名字」：名字卡還在，併回後請到清單看")
    return {"蓋掉": lost, "留著": kept, "收掉": names.collect_preview(workdir, after)}


def annotate(workdir: str | Path, items: list[dict]) -> None:
    """切出來的段落卡加 `併回`：{後段：不是切出來的第一段（這種卡不放「併進上一段」）}。就地改。"""
    workdir = Path(workdir)
    records = valid(workdir)
    for it in items:
        if it["類型"] in ("學員段落", "改成老師") and _find(records, it["id"]):
            it["併回"] = {"後段": any(it["id"] in r["片"][1:] for r in records)}


def merge_back(workdir: str | Path, tid: str, *, seen: list | None = None, dry_run: bool = False) -> dict:
    """`POST /api/turns/unsplit`：併回切開前。`試跑` 只回要確認的事；有要確認的事時，`確認過` 要帶回同一份清單。"""
    from bookclub import needs
    from bookclub import turns as turns_mod

    workdir = Path(workdir)
    with undo.lock:
        records = prune(workdir)
        rec = _find(records, tid)
        if rec is None:
            raise ValueError(GONE)
        with turns_mod._lock:
            data = wd.read_json(turns_mod.turns_path(workdir))
            ch = changes(workdir, rec, data)
            orig = rec["原段"]
            teacher = orig.get("說話者") == "老師"
            must = ch["蓋掉"] + ch["留著"] + ch["收掉"] + (["老師"] if teacher else [])
            if dry_run:
                return {"ok": True, **ch, "老師": teacher, "要確認": must}
            if must and list(seen or []) != must:
                raise ValueError(CHANGED)
            gone = set(rec["片"])
            ts = data["段落"]
            data["段落"] = _merged_turns(rec, ts)
            if rec.get("原學員") is not None:   # 那位學員的段落都改掉過：本名、代號等照切開時的放回
                data.setdefault("學員", {}).setdefault(orig["說話者"], copy.deepcopy(rec["原學員"]))
            turns_mod._recount_people(data)
            wd.write_json(turns_mod.turns_path(workdir), data)
        dropped = [r for r in records if r is rec or set(r["片"]) <= gone]   # 這一筆，以及在這幾段裡面再切的
        rest = [r for r in records if r not in dropped]
        for r in rest:
            for d in dropped:
                if d is not rec:   # 裡面更後來的切開跟著沒了
                    (r.get("再切前") or {}).pop(str(d["號"]), None)
            before = (r.get("再切前") or {}).pop(str(rec["號"]), None)
            if before is not None:   # 併回的是裡面那一次：外層回到那次再切之前
                r["片"] = [i for i in r["片"] if i == orig["id"] or i not in gone]
                r["段"] = {i: r["段"][i] for i in r["片"]}
                r["段"][orig["id"]] = before["快照"]
        _save(workdir, rest)
        for i in gone:
            undo.drop(workdir, f"學員段落:{i}")
        undo.prune(workdir)
        prune(workdir)
    try:   # 第 5 步「已改，等重做」：併回之後跟這一版一樣的話拿掉
        needs.unmark_edited(workdir, f"學員段落:{orig['id']}")
    except Exception as e:  # noqa: BLE001 — 新紀錄出錯不擋併回
        needs.note_error(workdir, "併回切開前", e)
    return {"ok": True, "id": orig["id"], "老師": teacher}
