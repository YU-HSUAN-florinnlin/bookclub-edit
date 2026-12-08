"""舊集數「依性別重新檢查代號」（12-04 #326，設計 40 號）。

起因：代號以前不看性別就配（或沒把握時兩邊名單都挑），舊集數可能有女生配到男名。這裡只處理「自動配、人沒改過」的代號
（`epcodes.auto_unchanged`）；人手動選的、改過的絕不動：

- 性別有依據（`epcodes.code_gender`：名冊＞聲音＞AI 推測）、而且跟代號所屬名單的性別相反 → 換成同性別名單裡的新代號
- 沒依據（或兩邊判斷不一樣）→ 保留原代號、列在「保留」請人看一眼；保留的原因文字固定這幾種（前端對應成白話）：
  沒依據、兩邊判斷不一樣、這個代號有人手動用了、代號還有別人在用、女名用完、男名用完
- 新代號只從「這一集從沒用過」的挑（目前的代號、各個檔裡存過的代號、要念的文字裡出現過的名單代號、這一輪被換下來的舊代號
  都不算），也不跟名字撞；不回收舊代號，是因為 `epcodes.propagate` 遇到「甲的舊代號變成乙的新代號」分不出文字裡的是誰，不敢換
- 只改「自動配」那幾格：`代號自動配.json` 的標記、段落的本名代號（與學員的代號）、`自動配: True` 的人名決定、這個人的名字候選。
  其他格子即使值等於舊代號（人手動選了別名）一律不動，那個人改列「保留」（原因：這個代號有人手動用了）
- 句子裡的舊代號是逐字取代，中文沒有詞界（「馬克」會撞到「馬克杯」），所以每一格拿**自己的來源句**比（學員段落＝那段的原文；
  名字卡＝候選那一句；重疊、人工整段＝那幾秒的逐字稿）：
  - 來源句本來就有這個字串，或格子裡的舊代號比來源句提到這個人的次數多（分不出哪一處是人自己打的）→ 整格不換、標「要再看」
  - 找不到來源句 → 照換，同時標「要再看」
  - 其他照換
  「要再看」寫進那一格：`已確認` 設 False、`代號改過` 記舊代號（學員段落、名字覆核決定、重疊決定都一樣）

`recheck_codes(workdir)` 預覽：不會動代號與句子，但舊集數第一次可能會補寫人名清單的「性別」欄（`personnames.fill_genders`，
會問 Claude）。預覽每一筆多 `文字命中`（句子裡會換的處數）、`原文本來就有`（不換的處數）、`上下文`、`不換的上下文`、
`部分格子不換`、`不換格數`、`要再看格數`（含照換但找不到來源句的）。套用時帶了 `expected` 就不再問 Claude（預覽問過了）。
`recheck_codes(workdir, apply=True, expected=預覽清單)` 才套用：重新規劃後跟 `expected` 不同就拒絕、一個檔都不寫（回 `變了`）；
先把會動到的檔備份到 `<工作區>/備份/重配代號_<時間>/`（做法跟 `codeswap` 一樣），逐檔寫入途中失敗就用備份還原再丟錯。
"""

from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path

from bookclub import codeswap, epcodes
from bookclub import workdir as wd

BACKUP_PREFIX = "重配代號_"
CONTEXT_CHARS = 8   # 預覽的上下文：舊代號前後各幾個字（不印整句）
CONTEXT_MAX = 3     # 每一筆最多列幾處


def _fill_genders(workdir: Path) -> dict:
    """舊人名清單沒有「性別」欄的，先補一次（問 Claude）；補不起來就照現有欄位繼續，不丟例外。
    回 {失敗, 補了, 不確定}。"""
    from bookclub import personnames

    try:
        r = personnames.fill_genders(workdir) or {}
    except Exception as exc:  # noqa: BLE001 — 補性別失敗不擋重新檢查
        print(f"⚠️ 補人名性別失敗（照現有欄位繼續）：{type(exc).__name__}")
        return {"失敗": True, "補了": 0, "不確定": 0}
    return {"失敗": bool(r.get("失敗")), "補了": int(r.get("補了") or 0), "不確定": int(r.get("不確定") or 0)}


def _ever_used(workdir: Path, data: dict) -> set[str]:
    """這一集存過、用過的代號：目前的、各檔存代號的每一格、自動配標記，以及要念的文字裡出現過的名單代號
    （文字裡有「安娜」可能指另一個人，不能再發給別人）。"""
    used = {c for c in epcodes.episode_codes(workdir).values() if c}
    for _f, _what, box, key in codeswap._code_slots(data):
        used.add(box[key])
    used |= {c for c in epcodes._load_auto(workdir)["自動配"].values() if c}
    texts = [s["容器"][s["鍵"]] for s in codeswap._text_slots(data)]
    used |= {c for c in (*epcodes.CODE_POOL, *epcodes.OLD_CODE_POOL) if any(codeswap.count_in(t, c) for t in texts)}
    return used


def _sources(workdir: Path, data: dict):
    """回一個函式：要念的文字的一格（`codeswap._text_slots` 的一筆）→ 它自己的來源句（逐字稿原文）；找不到回 None。"""
    from bookclub import nameplan, review

    speakers = wd.read_json(wd.speakers_path(workdir), default={}) or {}
    sents = speakers.get("sentences") or (wd.read_json(wd.merged_transcript_path(workdir), default={}) or {}).get("sentences", [])
    ordered = sorted(sents, key=lambda s: s["start"])
    pos = {s["id"]: k for k, s in enumerate(ordered)}
    cands = (data.get("名字候選") or {}).get("candidates", []) or []
    dec = review.load_decisions(workdir)
    manual = {m.get("id"): m for m in dec["人工名字"]}
    ov = (wd.read_json(wd.overlap_path(workdir), default=None) or {}).get("overlaps", [])
    overlaps = {review.overlap_id(o): o for o in review.effective_overlaps(workdir, ov, dec)}

    def between(a, b) -> list[dict]:
        if a is None or b is None:
            return []
        return [s for s in ordered if s["end"] > a + 0.05 and s["start"] < b - 0.05]

    def source(slot: dict) -> str | None:
        if slot["檔"] == "段落":
            return slot["容器"].get("原文") or None
        kind, key = slot["卡片"].split(":", 1)
        found: list[dict] = []
        if kind == "重疊":
            o = overlaps.get(key)
            if o:
                found = between(o["start"], o["end"]) + (nameplan.overlap_sentence(o, ordered) or [])
        else:
            c = manual.get(key) or (cands[int(key) - 1] if key.isdigit() and 0 < int(key) <= len(cands) else None)
            if c:
                sid = nameplan.home_sentence(ordered, pos, c)
                found = nameplan.expand_sentence(ordered, pos[sid]) if sid in pos else between(c.get("start"), c.get("end"))
                found = found + between(*((data.get("名字覆核決定") or {}).get(key, {}).get("整句起訖") or (None, None)))
        if not found:
            return None
        return "".join(s.get("text") or "" for s in sorted({s["id"]: s for s in found}.values(), key=lambda s: s["start"]))

    return source


def _spellings(workdir: Path, data: dict, real: str) -> set[str]:
    """逐字稿裡可能用來叫這個人的寫法：本名、名冊的其他寫法、人名清單、③ 選了同一人的、名字候選抓到的字。"""
    from bookclub import personnames

    out = {real} | {w for w, c in _canon(workdir).items() if c == real}
    for p in (wd.read_json(personnames.people_path(workdir), default=None) or {}).get("人名", []):
        row = {p["名字"], *(p.get("其他寫法") or [])}
        if p.get("名冊本名") == real or out & row:
            out |= row
    out |= {n for n, d in (data.get("人名決定") or {}).items() if isinstance(d, dict) and d.get("同一人") == real}
    for c in (data.get("名字候選") or {}).get("candidates", []) or []:
        if c.get("canonical") == real:
            out |= {c.get("name"), c.get("matched_text")}
    return {w for w in out if w}


def _context(text: str, old: str) -> list[str]:
    """舊代號在文字裡的前幾處：前後各 8 個字、舊代號用【】框起來。"""
    out, at = [], 0
    while len(out) < CONTEXT_MAX:
        i = text.find(old, at)
        if i < 0:
            break
        out.append(f"{text[max(0, i - CONTEXT_CHARS):i]}【{old}】{text[i + len(old):i + len(old) + CONTEXT_CHARS]}")
        at = i + len(old)
    return out


def _scan_text(workdir: Path, data: dict, change: list[dict]) -> tuple[list[dict], list[dict]]:
    """每個要換的代號在要念的文字裡的狀況（判斷規則見檔案開頭）。回（要換的 [{格, 舊, 新, 處}], 要再看的 [{格, 舊, 處}]）；
    同一格可能兩邊都有（找不到來源句：照換也要再看）。同時把處數、格數、上下文寫進 change 的每一筆。"""
    source = _sources(workdir, data)
    said = {}
    for c in change:
        c.update({"文字命中": 0, "原文本來就有": 0, "上下文": [], "不換的上下文": [], "部分格子不換": False, "不換格數": 0, "要再看格數": 0})
        said[c["本名"]] = re.compile("|".join(map(re.escape, sorted(_spellings(workdir, data, c["本名"]), key=len, reverse=True))))
    swap, review_ = [], []
    for s in codeswap._text_slots(data):
        txt = s["容器"][s["鍵"]]
        hits = [(c, codeswap.count_in(txt, c["舊"])) for c in change]
        if not any(n for _c, n in hits):
            continue
        src = source(s)
        # 老師的段落第 3 步不列卡片、這份校對稿也不拿來念：能換就照換（之後改回學員才不會帶舊代號），但不算數、不標要再看
        hidden = s["檔"] == "段落" and s["容器"].get("說話者") == "老師"
        for c, n in hits:
            if not n:
                continue
            mentions = len(said[c["本名"]].findall(src or ""))
            # shortcut: 只能整格不換，分不出同一格裡哪一處是代號、哪一處是一般詞；要逐處換得先在寫入代號時記下位置
            keep = src is not None and (codeswap.count_in(src, c["舊"]) > 0 or mentions < n)   # 來源句沒提到這個人：多半是人打的詞
            if not keep:
                swap.append({"格": s, "舊": c["舊"], "新": c["新"], "處": n})
            if hidden:
                continue
            if keep:
                c["原文本來就有"] += n
                c["不換格數"] += 1
                c["部分格子不換"] = True
                c["不換的上下文"] += _context(txt, c["舊"])
            else:
                c["文字命中"] += n
                c["上下文"] += _context(txt, c["舊"])
            if keep or src is None:
                c["要再看格數"] += 1
                review_.append({"格": s, "舊": c["舊"], "處": n})
    for c in change:
        c["上下文"], c["不換的上下文"] = c["上下文"][:CONTEXT_MAX], c["不換的上下文"][:CONTEXT_MAX]
    return swap, review_


def _canon(workdir: Path) -> dict[str, str]:
    from bookclub import names

    return {r["寫法"]: r["canonical"] for r in names.load_roster(epcodes._setting(workdir, "名冊.csv"))}


def _manual_holders(workdir: Path, data: dict, pending: dict[str, str]) -> set[str]:
    """人手動用著的代號：存代號的格子裡、不屬於「這個人自動配的那幾格」、值卻是這個人舊代號的。回傳那些代號。"""
    auto = epcodes._load_auto(workdir)["自動配"]
    canon = _canon(workdir)
    held: set[str] = set()
    turns = data.get("段落") or {}
    for real, code in (turns.get("本名代號") or {}).items():
        if code and not (pending.get(real) == code and auto.get(real) == code):
            held.add(code)
    for p in (turns.get("學員") or {}).values():
        code = p.get("代號")
        if code and not (p.get("本名") and pending.get(p["本名"]) == code and auto.get(p["本名"]) == code):
            held.add(code)
    for name, d in (data.get("人名決定") or {}).items():
        if isinstance(d, dict) and d.get("代號") and not (d.get("自動配") and pending.get(canon.get(name, name)) == d["代號"]):
            held.add(d["代號"])
    for m in (data.get("覆核決定") or {}).get("人工名字", []) or []:   # 人工補的名字：標的是這個人的才算跟著他（衍生），其他算手動
        if m.get("代號") and pending.get(canon.get(m.get("matched_text"), m.get("matched_text"))) != m["代號"]:
            held.add(m["代號"])
    return held & set(pending.values())


def _plan(workdir: Path, data: dict) -> tuple[list[dict], list[dict]]:
    pending = epcodes.auto_unchanged(workdir)
    dup = epcodes.duplicates(workdir)
    manual = _manual_holders(workdir, data, pending)
    olds = set(pending.values())
    used = _ever_used(workdir, data) | olds
    codes = dict(epcodes.episode_codes(workdir))
    change: list[dict] = []
    keep: list[dict] = []
    for real in sorted(pending):
        old = pending[real]
        cg = epcodes.code_pool_gender(old)
        g, basis = epcodes.code_gender(workdir, real)
        if cg is None:
            continue   # 不是名單上的代號（自己打的、舊英文名）：看不出性別，不處理
        if not g:
            keep.append({"本名": real, "代號": old, "原因": basis})   # 沒依據／兩邊判斷不一樣
            continue
        if g == cg:
            continue
        if old in manual:
            keep.append({"本名": real, "代號": old, "原因": "這個代號有人手動用了"})
            continue
        if old in dup:
            keep.append({"本名": real, "代號": old, "原因": "代號還有別人在用"})
            continue
        new = epcodes.pick_code(workdir, g, codes, skip=used)
        if not new:
            keep.append({"本名": real, "代號": old, "原因": f"{g}名用完"})
            continue
        used.add(new)   # 這一輪放出去的代號不再發給下一位（pick_code 的 skip）
        change.append({"本名": real, "舊": old, "新": new, "性別": g, "依據": basis})
    return change, keep


def _same_plan(change: list[dict], expected: list) -> bool:
    try:
        key = lambda x: (x["本名"], x["舊"], x["新"])  # noqa: E731
        return sorted(key(c) for c in change) == sorted(key(c) for c in expected)
    except (KeyError, TypeError):
        return False


def _backup(workdir: Path, files: dict[str, Path]) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    bdir = workdir / codeswap.BACKUP_DIR / f"{BACKUP_PREFIX}{stamp}"
    for p in files.values():
        if p.exists():
            dst = bdir / p.relative_to(workdir)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)
    return bdir


def _restore(workdir: Path, bdir: Path, files: dict[str, Path]) -> None:
    for p in files.values():
        src = bdir / p.relative_to(workdir)
        if src.exists():
            shutil.copy2(src, p)
        else:
            p.unlink(missing_ok=True)   # 原本沒有這個檔、這次寫出來的


def _mark_review(data: dict, cell: dict, olds: list[str]) -> None:
    """這一格寫上「要再看」：改回還沒確認、記下是哪個舊代號（跟 `epcodes.propagate` 的 unsure 路徑同一組欄位）。"""
    if cell["檔"] == "段落":
        box = cell["容器"]
    else:
        kind, key = cell["卡片"].split(":", 1)
        if kind == "重疊":
            box = cell["容器"]
        else:   # 名字卡（含人工整段）：確認狀態存在名字覆核決定
            if data.get("名字覆核決定") is None:
                data["名字覆核決定"] = {}
            box = data["名字覆核決定"].setdefault(key, {"tags": [], "note": ""})
    if cell["檔"] == "段落" or cell["卡片"].startswith("重疊:"):
        box["已確認"] = False   # 名字卡不動這欄：同一處多筆時主卡看它挑，改了會換成另一個人（畫面看 `代號改過` 算還沒確認）
    box["代號改過"] = "、".join(sorted({*olds, *[x for x in (box.get("代號改過") or "").split("、") if x]}))


def _apply_edits(data: dict, change: list[dict], swap: list[dict], review_: list[dict], workdir: Path) -> list[dict]:
    """把換法寫進讀進來的資料（還沒存檔）。回「要再看」的清單 [{id, 卡片, 欄位, 代號, 處數}]。"""
    by_real = {c["本名"]: c for c in change}
    canon = _canon(workdir)
    auto = data.get("代號自動配")
    turns = data.get("段落") or {}
    for real, c in by_real.items():   # 只改自動配那幾格
        if isinstance(auto, dict) and (auto.get("自動配") or {}).get(real) == c["舊"]:
            auto["自動配"][real] = c["新"]
            auto.setdefault("依據", {})[real] = c["依據"]
            if (turns.get("本名代號") or {}).get(real) == c["舊"]:
                turns["本名代號"][real] = c["新"]
            for p in (turns.get("學員") or {}).values():
                if p.get("本名") == real and p.get("代號") == c["舊"]:
                    p["代號"] = c["新"]
    for name, d in (data.get("人名決定") or {}).items():
        c = by_real.get(canon.get(name, name))
        if c and isinstance(d, dict) and d.get("自動配") and d.get("代號") == c["舊"]:
            d["代號"] = c["新"]
            d["自動配依據"] = c["依據"]
    for m in (data.get("覆核決定") or {}).get("人工名字", []) or []:   # 人工補的名字指的是這個人：代號跟著他（衍生）
        c = by_real.get(canon.get(m.get("matched_text"), m.get("matched_text")))
        if c and m.get("代號") == c["舊"]:
            m["代號"] = c["新"]
    for f in ("名字候選", "學員名字候選"):   # 衍生資料：這個人的候選跟著新代號（sync 之後也會對齊）
        for cand in (data.get(f) or {}).get("candidates", []) or []:
            c = by_real.get(cand.get("canonical"))
            if c and not cand.get("敏感詞") and cand.get("代號") == c["舊"]:
                cand["代號"] = c["新"]
    for x in swap:
        cell = x["格"]
        cell["容器"][cell["鍵"]], _k = codeswap.replace_in(cell["容器"][cell["鍵"]], x["舊"], x["新"])
    todo: dict[tuple, dict] = {}
    for x in review_:
        cell = x["格"]
        row = todo.setdefault((cell["卡片"], cell["欄位"]), {"id": cell["卡片"].split(":", 1)[-1], "卡片": cell["卡片"], "欄位": cell["欄位"],
                                                          "代號": [], "處數": 0, "_cell": cell})
        row["代號"].append(x["舊"])
        row["處數"] += x["處"]
    out = []
    for row in todo.values():
        cell = row.pop("_cell")
        _mark_review(data, cell, row["代號"])
        out.append(row)
    snap = data.get("代號表紀錄")
    if isinstance(snap, dict):   # 快照跟著新代號：不然 sync 的 propagate 會把「原文本來就有」的格子又逐字換掉
        for c in change:
            if snap.get(c["本名"]) == c["舊"]:
                snap[c["本名"]] = c["新"]
    return out


def recheck_codes(workdir: str | Path, apply: bool = False, expected: list | None = None) -> dict:
    """見檔案開頭。回 {ok, 清單: [{本名, 舊, 新, 性別, 依據, 文字命中, 原文本來就有, 上下文, 不換的上下文}],
    保留: [{本名, 代號, 原因}], 備份, 已換, 要再看, 補性別失敗, 補性別: {補了, 不確定}}。

    `expected`（套用時帶預覽的清單 [{本名, 舊, 新}]）：重新規劃的結果跟它不同就不套用、不寫任何檔，回 `ok: False, 變了: True`
    加上最新的預覽；沒帶（None）視為舊的呼叫，照舊直接套用。套用寫檔失敗會用備份還原再丟例外；
    檔案都換好了、只有最後同步（`epcodes.sync`）出錯時不丟例外，回 `警告`。"""
    from bookclub import personnames, review
    from bookclub import turns as turns_mod

    workdir = Path(workdir)
    # 套用時帶了預覽清單：性別在預覽時問過了，不在寫入鎖裡再等 Claude 一次
    gen = {"失敗": False, "補了": 0, "不確定": 0} if apply and expected is not None else _fill_genders(workdir)
    with epcodes._auto_lock:   # 跟自動配、手動選代號同一把鎖：挑新代號到寫入之間不被插隊
        data = codeswap._load(workdir)
        data["代號自動配"] = wd.read_json(epcodes.auto_path(workdir), default=None)
        change, keep = _plan(workdir, data)
        swap, review_ = _scan_text(workdir, data, change)
        result = {"ok": True, "清單": change, "保留": keep, "備份": None, "已換": 0, "要再看": [],
                  "補性別失敗": gen["失敗"], "補性別": {"補了": gen["補了"], "不確定": gen["不確定"]}}
        if apply and expected is not None and not _same_plan(change, expected):
            return {**result, "ok": False, "變了": True}
        if not apply or not change:
            return result
        files = codeswap._files(workdir)   # 含代號表紀錄（快照）
        files["代號自動配"] = epcodes.auto_path(workdir)
        pp = personnames.people_path(workdir)
        if pp.exists():
            files["人名清單"] = pp
        with turns_mod._lock, review._lock:
            bdir = _backup(workdir, files)
            before = {k: wd.read_json(p, default=None) for k, p in files.items()}
            data = {k: wd.read_json(p, default=None) for k, p in files.items()}
            swap, review_ = _scan_text(workdir, data, change)
            result["要再看"] = _apply_edits(data, change, swap, review_, workdir)
            try:
                for k, p in files.items():
                    if data.get(k) is not None and data[k] != before[k]:
                        wd.write_json(p, data[k])
            except Exception:
                _restore(workdir, bdir, files)   # 寫到一半失敗：還原已經寫的檔，不留半套
                raise
        result["備份"] = str(bdir.relative_to(workdir))
        result["已換"] = len(change)
    try:
        epcodes.sync(workdir)   # 名字候選的代號對齊；代號表紀錄的快照跟著新的
    except Exception as exc:  # noqa: BLE001 — 檔案已經換好，同步出錯不能讓前端顯示「沒有換成」
        result["警告"] = f"英文名和句子已經換好，但名字候選沒有同步成功（{type(exc).__name__}），請重新整理畫面確認。"
    return result
