"""流程第 1 步的第四個零件：找名字。

在老師的句子裡找名冊上的學員名字（精確比對＋讀音放寬）與敏感詞（精確比對），
每筆判斷句首／句中／句尾、建議做法，並算出「名字那一小段」的建議切點——方案 1
（宇軒 2026-09-23 定案，不做逐字對位）：以 Groq 的字層級時間為初值，再用音量
找最近的停頓修正切點，切點不落在相鄰的字裡面。

隱私：名冊、敏感詞、學員說的內容都是個資。這支模組可以讀、可以寫進
`workdir/名字候選.json`（供覆核網頁使用），但任何終端機 print 或回傳給呼叫端
的統計摘要都只放時間、數字、層級——不印名字、不印句子內容。
"""

from __future__ import annotations

import csv
import functools
import io
import re
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from bookclub import csvfile
from bookclub.workdir import fingerprint, name_candidates_dir, names_path, read_json, write_json

# ---------- 讀音放寬（照 spikes/nametest/name_test_ab.py 驗證過的做法） ----------

INIT_CANON = {"zh": "z", "ch": "c", "sh": "s", "n": "l", "f": "h"}
FINAL_CANON = {"in": "ing", "en": "eng", "an": "ang", "ian": "iang"}
LEVEL_ORDER = {"精確": 0, "A1": 1, "A2": 2}
# 信心分級（宇軒 2026-09-24 定案）：只由讀音放寬層級決定，跟切點信心是兩件事。
# 精確命中最可信；A1（同音不同調）次之；A2（放寬台灣口音常混的音）最容易誤抓
# （疊字、地名這類假警報幾乎都出在這層），標「低」但仍然列入候選讓人決定。
LEVEL_CONFIDENCE = {"精確": "高", "A1": "中", "A2": "低"}

# ---------- 切點修正 ----------

PAUSE_SEARCH_S = 0.3      # 初始切點往前往後各找最多這麼多秒
PAUSE_FRAME_S = 0.02      # 音框長度，跟 refpick.FRAME 一致
PAUSE_CONTEXT_S = 1.0     # 算「安靜」門檻用的上下文範圍（比搜尋範圍寬，門檻才有意義）
PAUSE_DB_DROP = 20.0      # 音框音量比上下文裡最大聲的地方低這麼多 dB，算安靜
DEFAULT_BUFFER_S = 0.05   # 切點確定是乾淨停頓時，建議的前後緩衝
CANDIDATE_CLIP_PAD_S = 2.0  # 候選小段音檔，名字前後各留幾秒
# 10-04 #105：一個字的時間被拉長（轉文字時字橫跨被挖掉的靜音，第一堂 43:06.9 一個字 2.2 秒）→ 名字範圍照聲音縮短
STRETCHED_CHAR_S = 0.5    # 名字平均一個字超過這麼長，才去看聲音（正常一個字 0.2–0.4 秒）
TRIM_PAUSE_S = 0.3        # 名字範圍裡安靜這麼久以上，算真的停頓（範圍在這裡分段，挑真的有名字的那段）


@functools.lru_cache(maxsize=None)   # 10-16 #234：同一個字一再查拼音（2 小時的課、名冊 40 人要查幾百萬次）；字數有限，記憶體很小
def _syllable_parts(ch: str):
    from pypinyin import Style, lazy_pinyin

    ini = lazy_pinyin(ch, style=Style.INITIALS, strict=False)[0]
    fin = lazy_pinyin(ch, style=Style.FINALS, strict=False)[0]
    full = lazy_pinyin(ch)[0]
    return ini, fin, full


def _match_level(window: str, name: str, name_parts) -> str | None:
    if window == name:
        return "精確"
    win_parts = [_syllable_parts(c) for c in window]
    if all(w[2] == n[2] for w, n in zip(win_parts, name_parts)):
        return "A1"
    if all(
        INIT_CANON.get(w[0], w[0]) == INIT_CANON.get(n[0], n[0])
        and FINAL_CANON.get(w[1], w[1]) == FINAL_CANON.get(n[1], n[1])
        for w, n in zip(win_parts, name_parts)
    ):
        return "A2"
    return None


# ---------- 名冊、敏感詞 ----------

def _example_filter(name: str):
    """10-04 #107：範本的範例列（install.sh 複製過來的「範例學員」這類示範資料）不拿來比對。
    判斷沿用設定包匯出入用的 `profile.is_example_row`（第一欄的值是範本裡的範例列）。回傳 (表頭, 列) → 是不是範例列。"""
    from bookclub import profile

    keys = profile.example_keys(name)
    return lambda header, row: bool(keys) and profile.is_example_row(
        name, header, {k: (v or "").strip() for k, v in row.items() if k is not None}, keys)


OVERLAY_FILE = "名冊補充.csv"
_GENDER_WORDS = {"m": "男", "male": "男", "f": "女", "female": "女"}


def normalize_gender(raw) -> str:
    """名冊或補充檔的性別格子 → 「男」「女」或空字串。開頭是男／女就算（男生、女士、男性⋯⋯，跟 main 一樣）；
    其他認 M／F、Male／Female（不分大小寫、去空白）；再其他當沒填。"""
    s = str(raw or "").strip()
    return "男" if s.startswith("男") else "女" if s.startswith("女") else _GENDER_WORDS.get(s.lower(), "")


def _split_spellings(variants: str) -> list[str]:
    return [v.strip() for v in re.split(r"[、,，/]", variants or "") if v.strip()]


def _roster_rows(path: Path) -> list[dict]:
    """名冊的每一列（範例列不算）：[{中文名, 其他寫法（已拆開）, 代號, 性別}]。"""
    out = []
    is_example = _example_filter("名冊.csv")
    with io.StringIO(csvfile.read_text(path), newline="") as f:   # 10-03 #35：Excel 另存的 Big5 也讀得了
        reader = csv.DictReader(f)
        for row in reader:
            canonical = (row.get("中文名") or "").strip()
            if not canonical or is_example(reader.fieldnames or [], row):
                continue
            out.append({"中文名": canonical, "其他寫法": _split_spellings(row.get("其他寫法") or ""),
                        "代號": (row.get("英文代號") or "").strip(), "性別": normalize_gender(row.get("性別"))})
    return out


def _read_overlay_rows(path: Path) -> tuple[list[dict], str | None]:
    """補充檔的每一列 [{寫法, 正確名字, 性別}]（範例列不算）；回傳 (列, 警告)。檔案不存在、表頭沒有「寫法」、讀不懂＝沒有列，不丟例外。"""
    path = Path(path)
    if not path.is_file():
        return [], None
    try:
        text = csvfile.read_text(path)
        with io.StringIO(text, newline="") as f:
            reader = csv.DictReader(f)
            header = [h.strip() for h in (reader.fieldnames or []) if h]
            if not text.strip():
                return [], None
            if "寫法" not in header:
                return [], "表頭沒有「寫法」欄"
            is_example = _example_filter(OVERLAY_FILE)
            out = []
            for row in reader:
                row = {(k or "").strip(): (v or "").strip() for k, v in row.items() if k}
                if row.get("寫法") and not is_example(header, row):
                    out.append({"寫法": row["寫法"], "正確名字": row.get("正確名字", ""),
                                "性別": normalize_gender(row.get("性別"))})
            return out, None
    except (OSError, ValueError, csv.Error):   # CsvEncodingError 是 ValueError、UnicodeError 也是
        return [], "讀不懂這個檔（編碼或格式）"


ALIAS_REDIRECT = "正確名字是別人的其他寫法，已改指向本名"   # 補充檔 `忽略` 的固定說法之一
DUPLICATE = "重複的寫法（只用第一筆）"


def _parse_overlay(path: Path, roster_rows: list[dict] | None) -> tuple[dict, str | None]:
    """補充檔 → {"對照": {寫法: 最終正確名字}, "性別": {寫法: 男|女}, "忽略": [{寫法, 原因}]}。
    roster_rows＝`_roster_rows` 的結果（None＝沒有名冊可對，不檢查「寫法」存不存在）。「正確名字」可以不在名冊；
    它是名冊上別人的「其他寫法」時，改指向擁有那個寫法的那一列的中文名（不然兩邊對不上）。鏈狀解到最後一層，遇到環整條都忽略。"""
    rows, warn = _read_overlay_rows(path)
    roster_names = None if roster_rows is None else {r["中文名"] for r in roster_rows}
    owner: dict[str, str] = {}   # 其他寫法 → 擁有它的那一列的中文名
    for r in roster_rows or []:
        for w in r["其他寫法"]:
            owner.setdefault(w, r["中文名"])
    ignored: list[dict] = []
    raw: dict[str, str] = {}
    gender: dict[str, str] = {}
    seen: set[str] = set()
    for r in rows:
        k, target = r["寫法"], r["正確名字"]
        if roster_names is not None and k not in roster_names:
            if target or r["性別"]:
                ignored.append({"寫法": k, "原因": "寫法不在名冊"})
            continue
        if k in seen:   # 同一個寫法出現第二次：整列不用（性別、正確名字都只看第一筆）
            ignored.append({"寫法": k, "原因": DUPLICATE})
            continue
        seen.add(k)
        if r["性別"]:
            gender[k] = r["性別"]
        if not target:
            continue
        if roster_names is not None and target not in roster_names and target in owner and owner[target] != k:
            target = owner[target]
            ignored.append({"寫法": k, "原因": ALIAS_REDIRECT})
        elif roster_names is not None and target not in roster_names and owner.get(target) == k:
            target = k   # 正確名字就是自己的其他寫法：算指向自己（只記一筆）
        if target == k:
            if not r["性別"]:   # 只填性別、正確名字寫自己：性別照用，不算被忽略
                ignored.append({"寫法": k, "原因": "指向自己"})
        else:   # 正確名字可以不在名冊（報名名單的真名多半不在名冊）
            raw[k] = target
    final: dict[str, str] = {}
    for k in raw:
        seen_k, cur = {k}, raw[k]
        while cur in raw and cur not in seen_k:
            seen_k.add(cur)
            cur = raw[cur]
        if cur in raw:   # 走回走過的人＝環
            ignored.append({"寫法": k, "原因": "對照有環"})
        else:
            final[k] = cur
    return {"對照": final, "性別": gender, "忽略": ignored}, warn


def load_overlay(path: Path, roster: Path | None = None) -> dict:
    """讀名冊補充檔本身（`名冊補充.csv`，欄位：寫法,正確名字,性別）→
    {"對照": {寫法: 最終正確名字}, "性別": {寫法: "男"|"女"}, "忽略": [{"寫法","原因"}]}。
    名冊用 `roster`，沒給就找補充檔旁邊的 `名冊.csv`（都沒有就不檢查「寫法」存不存在）。不存在、壞檔、表頭不對＝空結構，不丟例外。
    「正確名字」可以不在名冊。「原因」固定說法：指向自己、對照有環、寫法不在名冊、重複的寫法、正確名字是別人的其他寫法。不印名字。"""
    path = Path(path)
    rp = Path(roster) if roster else path.parent / "名冊.csv"
    rows = None
    if rp.is_file():
        try:
            rows = _roster_rows(rp)
        except (OSError, ValueError, csv.Error):
            rows = None
    return _parse_overlay(path, rows)[0]


def _apply_overlay(rows: list[dict], ov: dict) -> tuple[dict, dict, dict, list[str]]:
    """名冊的列＋解好的補充 → ({中文名: 最終名字}, {中文名: 性別}, {名冊沒有的正確名字: 性別}, 性別衝突的最終正確名字)。
    性別以「最終正確名字那個人」為單位（併進來的列＋他自己那一列，同一個人底下每一列拿到同一個性別）：自己名冊有填就用名冊；
    沒有用補充；再沒有就找最終那個人的（最終那個人在名冊上：名冊／補充；不在名冊：所有指向他的列的性別）。
    同一個人底下說法不一致＝衝突：名冊自己填的互相不同→這個人每一列都當沒填（回傳的性別是空字串，呼叫端不要再退回名冊那格）；
    名冊沒填、各列補充檔給的性別不同，或補充跟名冊那位不同→這幾列的補充性別當沒填（名冊有填的照用）。都列入衝突。"""
    roster_names = {r["中文名"] for r in rows}
    own: dict[str, str] = {}
    for r in rows:
        if r["性別"] and r["中文名"] not in own:
            own[r["中文名"]] = r["性別"]
    members: dict[str, list[str]] = {}   # 最終正確名字 → 名冊上算他的列（含他自己那一列）
    for r in rows:
        k = r["中文名"]
        if k not in members.setdefault(ov["對照"].get(k, k), []):
            members[ov["對照"].get(k, k)].append(k)
    said: dict[str, dict[str, str]] = {}   # 最終正確名字 → {寫法: 補充檔給的性別}（名冊自己沒填的列，含他自己那一列）
    for f, ks in members.items():
        for k in ks:
            if k not in own and ov["性別"].get(k):
                said.setdefault(f, {})[k] = ov["性別"][k]
    roster_said = {f: {own[k] for k in ks if k in own} for f, ks in members.items()}
    blank = {f for f, g in roster_said.items() if len(g) > 1}   # 名冊自己就互相矛盾
    clash = blank | {f for f, g in said.items() if len(set(g.values()) | roster_said.get(f, set())) > 1}
    voided = {k for f in clash for k in said.get(f, {})}
    base = {k: own.get(k) or v for k, v in ov["性別"].items() if k not in voided}
    base.update(own)
    new_gender = {f: next(iter(set(g.values()))) for f, g in said.items() if f not in roster_names and f not in clash}
    gender: dict[str, str] = {}
    for r in rows:
        k = r["中文名"]
        step = ov["對照"].get(k, k)
        if step in blank:
            gender[k] = ""
            continue
        g = base.get(k, "")
        if not g and step != k:   # 對照已經解到最後一層，只需要看最終那個人
            g = base.get(step, "") if step in roster_names else new_gender.get(step, "")
        if g and not gender.get(k):
            gender[k] = g
    return dict(ov["對照"]), gender, new_gender, sorted(clash)


def overlay_report(path: Path) -> dict:
    """給呼叫端看補充檔套得怎麼樣（**只有數字**，不含名字、代號、逐字稿）：
    {"有補充檔", "對照數", "新增正確名字數"（不在名冊、由對照新增的人數）, "補上性別數", "性別衝突數",
     "重複數", "忽略數", "忽略原因": {固定說法: 幾筆}, "警告"}。`path` 是名冊.csv。"""
    path = Path(path)
    ovp = path.parent / OVERLAY_FILE
    rep = {"有補充檔": ovp.is_file(), "對照數": 0, "新增正確名字數": 0, "補上性別數": 0, "性別衝突數": 0,
           "重複數": 0, "忽略數": 0, "忽略原因": {}, "警告": None}
    if not ovp.is_file():
        return rep
    try:
        rows = _roster_rows(path) if path.exists() else None
    except (OSError, ValueError, csv.Error):
        rows = None
    ov, warn = _parse_overlay(ovp, rows)   # 本機沒有（或讀不懂）名冊時，照補充檔本身算：不檢查「寫法」在不在名冊、也沒有補上性別
    rows = rows or []
    own = {}
    for r in rows:
        if r["性別"]:
            own.setdefault(r["中文名"], r["性別"])
    _, gender, _new_g, g_conf = _apply_overlay(rows, ov)
    present = {r["中文名"] for r in rows}
    why: dict[str, int] = {}
    for x in ov["忽略"]:
        why[x["原因"]] = why.get(x["原因"], 0) + 1
    rep.update({"對照數": len(ov["對照"]), "警告": warn, "忽略數": len(ov["忽略"]), "忽略原因": why, "重複數": why.get(DUPLICATE, 0),
                "新增正確名字數": len({f for f in ov["對照"].values() if f not in present}),
                "性別衝突數": len({k for k, g in ov["性別"].items() if k in own and own[k] != g} | set(g_conf)),
                "補上性別數": sum(1 for n in present if n not in own and gender.get(n))})
    return rep


def load_roster(path: Path, overlay: bool = True) -> list[dict]:
    """讀 `名冊.csv`（欄位：中文名,其他寫法,英文代號,聲線,性別），展開成
    [{"寫法": 中文名或其他寫法, "canonical": 中文名, "代號": 英文代號, "性別": 男|女|"", "原本canonical": 疊加前的 canonical}, ...]，
    一個人可能對應好幾筆（本名＋其他寫法各一筆）。範本的範例列不算（#107）。
    overlay=True 且檔名是 `名冊.csv` 時，再疊上旁邊的 `名冊補充.csv`（#332）：補充檔說某一列「其實是另一列那個人」，
    這一列的所有寫法 canonical 都改成那個人的名字；性別名冊空白才補。那個人不在名冊時，把他自己也加成一筆
    （寫法＝canonical＝他的名字，代號空白），多個寫法指向同一個人只加一次。補充檔不存在或壞了＝照沒有。"""
    path = Path(path)
    if not path.exists():
        return []
    rows = _roster_rows(path)
    final: dict[str, str] = {}
    gender: dict[str, str] = {}
    new_gender: dict[str, str] = {}
    if overlay and path.name == "名冊.csv":
        ov, _warn = _parse_overlay(path.parent / OVERLAY_FILE, rows)
        final, gender, new_gender, _conf = _apply_overlay(rows, ov)
    out = []
    for row in rows:
        base = row["中文名"]
        canonical = final.get(base, base)
        g = gender[base] if base in gender else row["性別"]   # 空字串＝這個人名冊自己互相矛盾，當沒填（不退回名冊那一格）
        for w in [base, *row["其他寫法"]]:
            out.append({"寫法": w, "canonical": canonical, "代號": row["代號"], "性別": g, "原本canonical": base})
    have = {r["寫法"] for r in out}
    for f in dict.fromkeys(final.values()):   # 正確名字不在名冊：把他本人也加成一個寫法，逐字稿裡唸對的名字才比得到
        if f not in have:
            out.append({"寫法": f, "canonical": f, "代號": "", "性別": new_gender.get(f, ""), "原本canonical": f})
            have.add(f)
    return out


def roster_duplicate_spellings(path: Path) -> list[dict]:
    """10-03 第八批（#12）：名冊裡同一個寫法（中文名或其他寫法）出現在兩列以上 → [{寫法, 列: [列號…]}]。
    列號照試算表：標題列算第 1 列。同一處名字會同時比中兩個人、出兩張卡；讓人決定是不是同一人。"""
    path = Path(path)
    if not path.exists():
        return []
    rows: dict[str, list[int]] = {}
    with io.StringIO(csvfile.read_text(path), newline="") as f:   # 10-03 #35：Excel 另存的 Big5 也讀得了
        for n, row in enumerate(csv.DictReader(f), start=2):
            canonical = (row.get("中文名") or "").strip()
            if not canonical:
                continue
            spells = {canonical} | {v.strip() for v in re.split(r"[、,，/]", row.get("其他寫法") or "") if v.strip()}
            for w in spells:
                rows.setdefault(w, []).append(n)
    return [{"寫法": w, "列": ns} for w, ns in sorted(rows.items(), key=lambda kv: kv[1]) if len(ns) > 1]


def load_sensitive_words(path: Path) -> list[dict]:
    """讀 `敏感詞.csv`（欄位：原詞,替代詞）。範本的範例列不算（#107）。"""
    path = Path(path)
    if not path.exists():
        return []
    out = []
    is_example = _example_filter("敏感詞.csv")
    with io.StringIO(csvfile.read_text(path), newline="") as f:   # 10-03 #35：Excel 另存的 Big5 也讀得了
        reader = csv.DictReader(f)
        for row in reader:
            orig = (row.get("原詞") or "").strip()
            repl = (row.get("替代詞") or "").strip()
            if orig and not is_example(reader.fieldnames or [], row):
                out.append({"寫法": orig, "canonical": orig, "代號": repl})
    return out


# ---------- 排除清單（宇軒逐筆聽過後回報的誤抓） ----------

def load_exclusion_list(path: Path) -> list[dict]:
    """讀 `名字排除清單.csv`（欄位：詞,原因,建立日期）。檔案不存在就回傳空列表——
    這份清單是宇軒逐筆聽過候選之後才會有的人工回報，不是必要輸入。"""
    path = Path(path)
    if not path.exists():
        return []
    out = []
    with io.StringIO(csvfile.read_text(path), newline="") as f:   # 10-03 #35：Excel 另存的 Big5 也讀得了
        for row in csv.DictReader(f):
            term = (row.get("詞") or "").strip()
            reason = (row.get("原因") or "").strip()
            created = (row.get("建立日期") or "").strip()
            if term:
                out.append({"詞": term, "原因": reason, "建立日期": created})
    return out


def _normalize_match_text(s: str) -> str:
    """排除清單比對用：只留下中英文數字字元，忽略標點與空白——跟 `_clean_char_indices`
    篩掉標點空白的邏輯一致，這樣清單裡寫「風，風」也能比對到候選記下的「風風」。"""
    return "".join(re.findall(r"[\w一-鿿]", s, re.UNICODE))


def _build_exclusion_lookup(exclusions: list[dict]) -> dict[str, str]:
    """回傳 {正規化後的詞: 原因}；同一個正規化字串出現多次，留第一筆的原因。"""
    lookup: dict[str, str] = {}
    for row in exclusions:
        key = _normalize_match_text(row.get("詞", ""))
        if key and key not in lookup:
            lookup[key] = row.get("原因", "")
    return lookup


# ---------- 字層級時間軸：把 word 展開成逐字時間（線性內插） ----------

def _char_timeline(words: list[dict]) -> list[dict]:
    """把 words（可能一個 word 不只一個字）展開成逐字時間，[{"ch","start","end","word_idx"}]，
    字內時間用該 word 的區間線性內插。標點、空白照樣展開（比對時再濾掉），這樣位置索引才
    跟時間軸對得整齊。"""
    chars: list[dict] = []
    for wi, w in enumerate(words):
        text = w.get("word") or ""
        s, e = w.get("start", 0.0), w.get("end", 0.0)
        n = len(text)
        if n == 0:
            continue
        dur = (e - s) / n
        for i, ch in enumerate(text):
            chars.append({
                "ch": ch,
                "start": s + dur * i,
                "end": s + dur * (i + 1),
                "word_idx": wi,
            })
    return chars


def _clean_char_indices(chars: list[dict]) -> list[int]:
    """回傳非空白／非標點字元在 chars 裡的索引清單，供滑動視窗比對用。"""
    return [i for i, c in enumerate(chars) if re.match(r"[\w一-鿿]", c["ch"], re.UNICODE)]


def _scan_chars_for_terms(chars: list[dict], clean_idx: list[int], terms: list[dict]) -> list[dict]:
    """在 chars（用 clean_idx 篩過標點空白）裡找每個候選詞（名冊寫法或敏感詞），
    回傳命中清單：[{"term": term_dict, "level": 精確/A1/A2, "start_ci": clean_idx 位置,
    "end_ci": clean_idx 位置（不含）, "text": 逐字稿裡實際比對到的那幾個字}]。"""
    clean_text = "".join(chars[i]["ch"] for i in clean_idx)
    hits = []
    for term in terms:
        name = term["寫法"]
        L = len(name)
        if L == 0 or L > len(clean_text):
            continue
        is_sensitive = "代號" in term and term.get("_sensitive")
        name_parts = None if is_sensitive else [_syllable_parts(c) for c in name]
        for i in range(len(clean_text) - L + 1):
            window = clean_text[i:i + L]
            if is_sensitive:
                level = "精確" if window == name else None
            else:
                level = _match_level(window, name, name_parts)
            if level is None:
                continue
            hits.append({"term": term, "level": level, "start_ci": i, "end_ci": i + L, "text": window})
    return hits


# ---------- 切點修正 ----------

def _find_pause_point(x: np.ndarray, sr: int, target_idx: int, lo_idx: int, hi_idx: int,
                       context_lo_idx: int, context_hi_idx: int) -> tuple[int, bool]:
    """在允許範圍 [lo_idx, hi_idx]（已經跟相鄰字的邊界夾好，不會切到字裡面）內，
    用「安靜門檻」（比 [context_lo_idx, context_hi_idx] 這段上下文裡最大聲的地方
    低 PAUSE_DB_DROP dB）找離 target_idx 最近的安靜音框，回傳
    (切點樣本索引, 是否找到乾淨停頓)。找不到就回傳 (target_idx 夾進允許範圍後, False)。"""
    fr = max(1, int(PAUSE_FRAME_S * sr))
    lo_idx = max(0, lo_idx)
    hi_idx = min(len(x), hi_idx)
    fallback = int(np.clip(target_idx, lo_idx, hi_idx))
    if hi_idx - lo_idx < fr:
        return fallback, False

    context_lo_idx = max(0, min(context_lo_idx, lo_idx))
    context_hi_idx = min(len(x), max(context_hi_idx, hi_idx))
    ctx = x[context_lo_idx:context_hi_idx]
    n_ctx = len(ctx) // fr
    if n_ctx == 0:
        return fallback, False
    ctx_db = 20 * np.log10(np.sqrt((ctx[: n_ctx * fr].reshape(n_ctx, fr) ** 2).mean(1) + 1e-12))
    loud_ref = float(np.percentile(ctx_db, 90))
    quiet_thr = loud_ref - PAUSE_DB_DROP

    seg = x[lo_idx:hi_idx]
    n = len(seg) // fr
    if n == 0:
        return fallback, False
    db = 20 * np.log10(np.sqrt((seg[: n * fr].reshape(n, fr) ** 2).mean(1) + 1e-12))
    quiet = db <= quiet_thr
    if not quiet.any():
        return fallback, False

    frame_centers = lo_idx + (np.arange(n) + 0.5) * fr
    order = np.argsort(np.abs(frame_centers - target_idx))
    for i in order:
        if quiet[i]:
            return int(round(frame_centers[i])), True
    return fallback, False


def _refine_cut(audio: np.ndarray, sr: int, target_t: float, lo_t: float, hi_t: float) -> tuple[float, bool]:
    """`_find_pause_point` 的秒數版本：lo_t/hi_t 是已經跟相鄰字夾好的允許範圍（秒）。"""
    target_idx = int(round(target_t * sr))
    lo_idx = int(round(max(lo_t, target_t - PAUSE_SEARCH_S) * sr))
    hi_idx = int(round(min(hi_t, target_t + PAUSE_SEARCH_S) * sr))
    context_lo_idx = int(round(max(0.0, target_t - PAUSE_CONTEXT_S) * sr))
    context_hi_idx = int(round((target_t + PAUSE_CONTEXT_S) * sr))
    idx, clean = _find_pause_point(audio, sr, target_idx, lo_idx, hi_idx, context_lo_idx, context_hi_idx)
    return idx / sr, clean


def _voiced_islands(audio: np.ndarray, sr: int, a: float, b: float) -> list[tuple[float, float]]:
    """[a, b] 裡有聲音的幾段（純函式）：安靜門檻跟 `_find_pause_point` 一樣（比前後 1 秒上下文最大聲的地方低
    PAUSE_DB_DROP dB），安靜連續 TRIM_PAUSE_S 秒以上才算分段；頭尾的安靜不算在任何一段裡。"""
    fr = max(1, int(PAUSE_FRAME_S * sr))
    lo, hi = max(0, int(a * sr)), min(len(audio), int(b * sr))
    c0, c1 = max(0, int((a - PAUSE_CONTEXT_S) * sr)), min(len(audio), int((b + PAUSE_CONTEXT_S) * sr))
    n, n_ctx = (hi - lo) // fr, (c1 - c0) // fr
    if n == 0 or n_ctx == 0:
        return []
    ctx = audio[c0:c0 + n_ctx * fr].reshape(n_ctx, fr)
    thr = float(np.percentile(20 * np.log10(np.sqrt((ctx ** 2).mean(1) + 1e-12)), 90)) - PAUSE_DB_DROP
    seg = audio[lo:lo + n * fr].reshape(n, fr)
    loud = 20 * np.log10(np.sqrt((seg ** 2).mean(1) + 1e-12)) > thr
    min_quiet = max(1, int(round(TRIM_PAUSE_S / PAUSE_FRAME_S)))
    islands: list[list[int]] = []
    quiet_run = min_quiet   # 開頭當成剛停頓完
    for k, v in enumerate(loud):
        if v:
            if quiet_run >= min_quiet or not islands:
                islands.append([k, k + 1])
            else:
                islands[-1][1] = k + 1
            quiet_run = 0
        else:
            quiet_run += 1
    t = lambda k: (lo + k * fr) / sr
    return [(t(i0), t(i1)) for i0, i1 in islands]


def _trim_stretched(audio: np.ndarray, sr: int, spans: list[tuple[float, float]]) -> tuple[float, float] | None:
    """10-04 #105（純函式）：名字每個字的時間 spans；平均一個字超過 STRETCHED_CHAR_S 秒、而且範圍裡有真的停頓
    （安靜 TRIM_PAUSE_S 秒以上）或頭尾一大段安靜時，回傳縮短後的 (起, 訖)；不用縮回傳 None。

    根本原因：轉文字送 Groq 前挖掉靜音，一個字橫跨接縫時，換算回原片就把挖掉的靜音整段包進去（舊工作區的逐字稿
    都是這樣；新轉的已經在 `transcribe._map_word` 擋掉）。名字的字是連著念的，所以只留
    有聲音的地方：保留跟所有正常長度的字重疊的有聲段（從第一段的開頭到最後一段的結尾，慢慢念、字中間有停頓的
    名字不會被縮成只剩一個字）。名字的字全都被拉長時，只有一段有聲音才縮；拿不準就回傳 None 沿用原本範圍——
    寧可消音範圍長，不可漏掉名字的一部分。"""
    a, b = spans[0][0], spans[-1][1]
    if b - a <= STRETCHED_CHAR_S * len(spans):
        return None
    islands = _voiced_islands(audio, sr, a, b)
    if not islands:
        return None
    normal = [(x, y) for x, y in spans if y - x <= STRETCHED_CHAR_S]
    if normal:
        hit = [isl for isl in islands if any(min(isl[1], y) > max(isl[0], x) for x, y in normal)]
        if not hit or any(not any(min(isl[1], y) > max(isl[0], x) for isl in islands) for x, y in normal):
            return None   # 有正常長度的字碰不到任何有聲段 → 拿不準
        lo, hi = hit[0][0], hit[-1][1]
    elif len(islands) == 1:
        lo, hi = islands[0]
    else:
        return None
    lo, hi = max(a, lo), min(b, hi)
    if hi - lo < 0.05 or (lo - a < TRIM_PAUSE_S and b - hi < TRIM_PAUSE_S):
        return None
    return lo, hi


# ---------- 位置與建議做法 ----------

def _position(start_ci: int, end_ci: int, n_clean: int) -> str:
    if start_ci == 0 and end_ci == n_clean:
        return "句首句尾"  # 整句只有這個詞，理論上很少見，仍要有個歸類
    if start_ci == 0:
        return "句首"
    if end_ci == n_clean:
        return "句尾"
    return "句中"


def _suggest_action(position: str, start_clean: bool, end_clean: bool) -> tuple[str, str | None]:
    """回傳 (建議做法, 原因)。方案 1（09-23 定案）：找不到乾淨切點就整句換掉；
    切點都乾淨的話，沿用 02 規格——句首／句尾且前後有停頓 → 直接消音，否則只換名字。"""
    if not (start_clean and end_clean):
        return "整句換掉", "找不到乾淨切點（前後 0.3 秒內沒有夠安靜的停頓）"
    if position in ("句首", "句尾", "句首句尾"):
        return "直接消音", None
    return "只換名字", None


# ---------- 要掃哪些句子（10-04 #119） ----------

# 名字候選.json 的「掃描範圍」：2＝除了判成老師的句子，太短、不確定的句子、老師段落裡判成不是老師的句子也掃（#119）。
# 沒有這個欄位＝舊版（只掃判成老師的句子），重跑分析時會補掃放寬的那幾句、加在最後面（見 `find_names`）。
SCAN_SCOPE = 2
SOURCE_SHORT = "太短句"
SOURCE_UNSURE = "不確定句"
SOURCE_NOT_TEACHER = "老師段落裡的不是老師句"
SUPPLEMENT_TAG = "找名字範圍放寬後補找"


def _is_teacher(s: dict) -> bool:
    return s.get("label") == "老師"


def sentence_turn_roles(workdir: str | Path) -> dict[str, str]:
    """句子 id → 「老師」或「學員」（只讀檔）：有 `校對/段落.json` 就用它（含第 3 步人改過的說話者）；
    還沒有就用 `校對/段落_文字.json`（段落分析的文字那一半，分析第 2 步就存好了）；都沒有回傳空的。"""
    from bookclub import turns as turns_mod

    workdir = Path(workdir)
    for path in (turns_mod.turns_path(workdir), turns_mod.text_turns_path(workdir)):
        data = read_json(path, default=None)
        if not data or not data.get("段落"):
            continue
        out: dict[str, str] = {}
        for t in data["段落"]:
            who = t.get("說話者") or t.get("文字判斷")
            if not who:
                continue
            for sid in t.get("句子") or []:
                out[sid] = "老師" if who == "老師" else "學員"
        return out
    return {}


def extra_scope(sentences: list[dict], roles: dict[str, str]) -> dict[str, str]:
    """10-04 #119（純函式）：判成老師的句子之外，還要掃名字的句子 → 來源（太短句／不確定句／老師段落裡的不是老師句）。

    - 太短、不確定（以及其他不是「老師」「不是老師」的判斷）：除非落在學員段落，都要掃——寧可多出卡片讓人判斷，不可漏
    - 不是老師：落在老師段落才掃
    - 學員段落裡的句子照舊不掃（學員說的名字另有「學員名字候選」那一套，或整段重念時在校對稿換掉）
    `roles` 是 `sentence_turn_roles` 的結果；沒有段落資料（空的）時，太短、不確定的句子全掃，不是老師的句子不掃。"""
    out: dict[str, str] = {}
    for s in sentences:
        sid, lab = s.get("id"), s.get("label")
        if sid is None or lab == "老師":
            continue
        role = roles.get(sid)
        if lab == "不是老師":
            if role == "老師":
                out[sid] = SOURCE_NOT_TEACHER
        elif role != "學員":
            out[sid] = SOURCE_SHORT if lab == "太短" else SOURCE_UNSURE
    return out


# ---------- 主流程 ----------

def _load_terms(roster_path: Path, sensitive_path: Path | None) -> list[dict]:
    roster = load_roster(roster_path)
    for t in roster:
        t["_sensitive"] = False
    sensitive = load_sensitive_words(sensitive_path) if sensitive_path else []
    for t in sensitive:
        t["_sensitive"] = True
    return roster + sensitive


def _scan_sentences(sents: list[dict], owned: dict, terms: list[dict], exclusion_lookup: dict[str, str],
                    audio: dict, workdir: Path, clip_dir: Path, first_idx: int, annotate, write_clips: bool
                    ) -> tuple[list[dict], list[dict]]:
    """掃這幾句，回傳 (候選, 命中排除清單的)。`audio`：{path, sr, total_dur, data}，data 用到才載入（就地存回）。
    候選音檔檔名的編號從 `first_idx` 起算；`write_clips=False` 時不寫音檔（`inspect 名字 --重算` 用）。"""
    candidates: list[dict] = []
    excluded: list[dict] = []
    for sent in sents:
        sent_words = owned.get(sent.get("id"), [])
        if not sent_words:
            continue
        chars = _char_timeline(sent_words)
        clean_idx = _clean_char_indices(chars)
        if not clean_idx:
            continue
        hits = _scan_chars_for_terms(chars, clean_idx, terms)
        for hit in hits:
            term, level, matched_text = hit["term"], hit["level"], hit["text"]
            start_ci, end_ci = hit["start_ci"], hit["end_ci"]
            raw_start_t = chars[clean_idx[start_ci]]["start"]
            raw_end_t = chars[clean_idx[end_ci - 1]]["end"]

            excl_reason = exclusion_lookup.get(_normalize_match_text(matched_text))
            if excl_reason is not None:
                excluded.append({
                    "start": round(raw_start_t, 3),
                    "end": round(raw_end_t, 3),
                    "sentence_id": sent.get("id"),
                    "matched_text": matched_text,
                    "原因": excl_reason,
                })
                continue

            if audio.get("data") is None:
                audio["data"], audio["sr"] = sf.read(str(audio["path"]), dtype="float32")
            audio_full, sr, total_dur = audio["data"], audio["sr"], audio["total_dur"]

            stretched = _trim_stretched(audio_full, sr, [(chars[clean_idx[k]]["start"], chars[clean_idx[k]]["end"])
                                                         for k in range(start_ci, end_ci)])
            raw_len = raw_end_t - raw_start_t
            if stretched:   # 10-04 #105：字的時間被拉長，名字範圍照聲音縮短（直接消音才不會消掉一大段）
                raw_start_t, raw_end_t = stretched

            # 相鄰字的邊界：切點不可落在前一個字／後一個字裡面
            prev_bound = chars[clean_idx[start_ci - 1]]["end"] if start_ci > 0 else 0.0
            next_bound = chars[clean_idx[end_ci]]["start"] if end_ci < len(clean_idx) else total_dur

            start_t, start_clean = _refine_cut(audio_full, sr, raw_start_t, prev_bound, raw_start_t)
            end_t, end_clean = _refine_cut(audio_full, sr, raw_end_t, raw_end_t, next_bound)
            if end_t <= start_t:
                start_t, end_t = raw_start_t, raw_end_t

            position = _position(start_ci, end_ci, len(clean_idx))
            action, reason = _suggest_action(position, start_clean, end_clean)

            if start_clean and end_clean:
                confidence = "雙邊乾淨"
            elif start_clean or end_clean:
                confidence = "單邊乾淨"
            else:
                confidence = "都不乾淨"

            clip_start = max(0.0, start_t - CANDIDATE_CLIP_PAD_S)
            clip_end = min(total_dur, end_t + CANDIDATE_CLIP_PAD_S)
            clip_idx = first_idx + len(candidates)
            clip_name = f"{clip_idx:04d}_{clip_start:.1f}s.wav"
            clip_path = clip_dir / clip_name
            if write_clips and not clip_path.exists():
                s0, s1 = int(clip_start * sr), int(clip_end * sr)
                sf.write(str(clip_path), audio_full[s0:s1], sr)

            candidates.append({
                "start": round(start_t, 3),
                "end": round(end_t, 3),
                "sentence": sent.get("text", ""),
                "sentence_id": sent.get("id"),
                "name": term["寫法"],
                "canonical": term["canonical"],
                "代號": term["代號"],
                "敏感詞": bool(term.get("_sensitive")),
                "matched_text": matched_text,
                "比對層級": level,
                "信心": LEVEL_CONFIDENCE[level],
                "位置": position,
                "建議做法": action,
                "原因": reason,
                "切點信心": confidence,
                "建議緩衝秒數": DEFAULT_BUFFER_S,
                "候選音檔": str(clip_path.relative_to(workdir)),
                **({"逐字時間拉長秒數": round(raw_len, 3)} if stretched else {}),
                **(annotate(sent) if annotate else {}),
            })
    return candidates, excluded


def _stats(candidates: list[dict], excluded: list[dict]) -> dict:
    level_counts = {"精確": 0, "A1": 0, "A2": 0}
    confidence_level_counts = {"高": 0, "中": 0, "低": 0}
    action_counts: dict[str, int] = {}
    confidence_counts = {"雙邊乾淨": 0, "單邊乾淨": 0, "都不乾淨": 0}
    for c in candidates:
        if not c.get("敏感詞"):
            level_counts[c["比對層級"]] += 1
        confidence_level_counts[c["信心"]] += 1
        action_counts[c["建議做法"]] = action_counts.get(c["建議做法"], 0) + 1
        confidence_counts[c["切點信心"]] += 1
    return {
        "總筆數": len(candidates),
        "各層級筆數": level_counts,
        "信心分布": confidence_level_counts,
        "各建議做法筆數": action_counts,
        "切點信心分布": confidence_counts,
        "已自動排除數": len(excluded),
    }


def _source_counts(candidates: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in candidates:
        if c.get("來源"):
            out[c["來源"]] = out.get(c["來源"], 0) + 1
    return out


def _same_spot(a: dict, b: dict) -> bool:
    """同一句、同一個名冊寫法、起點差不到 0.05 秒：算同一筆候選（補找時不重複加）。"""
    return (a.get("sentence_id") == b.get("sentence_id") and a.get("name") == b.get("name")
            and abs(float(a["start"]) - float(b["start"])) < 0.05)


def supplement(
    audio_path: Path,
    workdir: Path,
    sentences: list[dict],
    words: list[dict],
    roster_path: Path,
    sensitive_path: Path | None = None,
    exclusion_path: Path | None = None,
    *,
    existing: list[dict],
    roles: dict[str, str] | None = None,
    clip_dir: Path | None = None,
    write_clips: bool = True,
) -> dict:
    """10-04 #119：只掃放寬的那幾句（`extra_scope`），回傳
        candidates: 現有候選（`existing`）裡沒有的新候選，每筆帶 `來源` 與 `補找`＝SUPPLEMENT_TAG
        找到: 放寬的句子裡找到的全部候選（含現有候選已經有的）
        已自動排除: 命中排除清單的
        多掃句數: {來源: 句數}
    不寫 `名字候選.json`（呼叫端決定要不要加進去）；`write_clips=False` 時也不寫候選音檔。
    新候選的音檔編號接在現有候選後面，原本的候選編號、覆核決定都不動。"""
    workdir = Path(workdir)
    roles = sentence_turn_roles(workdir) if roles is None else roles
    extra = extra_scope(sentences, roles)
    by_source: dict[str, int] = {}
    for v in extra.values():
        by_source[v] = by_source.get(v, 0) + 1
    terms = _load_terms(Path(roster_path), sensitive_path)
    if exclusion_path is None:
        exclusion_path = Path(roster_path).parent / "名字排除清單.csv"
    lookup = _build_exclusion_lookup(load_exclusion_list(exclusion_path))
    clip_dir = Path(clip_dir) if clip_dir else name_candidates_dir(workdir)
    if write_clips:
        clip_dir.mkdir(parents=True, exist_ok=True)
    found: list[dict] = []
    excluded: list[dict] = []
    if extra and terms:
        with sf.SoundFile(str(audio_path)) as f:
            audio = {"path": audio_path, "sr": f.samplerate, "total_dur": f.frames / f.samplerate, "data": None}
        found, excluded = _scan_sentences(
            [s for s in sentences if s.get("id") in extra], assign_words(sentences, words), terms, lookup, audio,
            workdir, clip_dir, len(existing), lambda s: {"來源": extra[s["id"]]}, write_clips)
    new = [{**c, "補找": SUPPLEMENT_TAG} for c in found if not any(_same_spot(o, c) for o in existing)]
    return {"candidates": new, "找到": found, "已自動排除": excluded, "多掃句數": by_source}


def find_names(
    audio_path: Path,
    workdir: Path,
    sentences: list[dict],
    words: list[dict],
    roster_path: Path,
    sensitive_path: Path | None = None,
    exclusion_path: Path | None = None,
    *,
    select=None,
    cache_path: Path | None = None,
    clip_dir: Path | None = None,
    use_cache: bool = True,
    annotate=None,
    extra_terms: list[dict] | None = None,
) -> dict:
    """在老師的句子裡找名冊上的名字與敏感詞。回傳 dict：
        candidates: 每筆 {start, end, sentence, name, canonical, code, position,
                          suggested_action, reason, cut_confidence, buffer_s,
                          clip_path, level, matched_text, 信心}
        已自動排除: 每筆 {start, end, sentence_id, matched_text, 原因}——matched_text
                    命中「名字排除清單」的候選，不進 candidates，記在這裡
        排除清單: 讀到的排除清單原始內容（詞/原因/建立日期），供覆核頁顯示
        統計: {總筆數, 各層級筆數, 各建議做法筆數, 切點信心分布, 已自動排除數}
        elapsed

    掃哪些句子（10-04 #119）：判成老師的句子先掃（候選照句子順序排在前面，跟以前一樣）；再掃 `extra_scope` 放寬的
    句子——太短、不確定的句子（不在學員段落裡的）、老師段落裡判成不是老師的句子——這些候選排在後面、多一個
    `來源` 欄位（太短句／不確定句／老師段落裡的不是老師句），信心照比對層級。段落資料見 `sentence_turn_roles`。

    `exclusion_path` 不給的話，預設抓 `roster_path` 同一層目錄下的
    `名字排除清單.csv`（宇軒的名冊、敏感詞、排除清單都放在同一個資料夾）；
    檔案不存在就當作沒有排除清單，照常運作。

    `workdir/名字候選.json` 已存在就直接讀出來回傳。舊版找的（沒有 `掃描範圍`）先補掃放寬的句子，新的候選加在最後面
    （原本的候選編號不變，覆核決定照舊對得上）。名字與句子內容只寫進檔案，不印在終端機。

    09-29 加（保留原聲學員講到名字，`bookclub/studentnames.py` 用）：`select(句子) → bool` 換掉「只掃老師」、
    `cache_path`／`clip_dir` 換存放位置、`use_cache=False` 不沿用舊結果、`annotate(句子) → dict` 每筆候選多加的欄位。
    給了 `select` 就只掃 `select` 選的句子（不放寬）。都不給時照上面的預設。
    """
    workdir = Path(workdir)
    audio_path = Path(audio_path)
    roster_path = Path(roster_path)
    cache_path = Path(cache_path) if cache_path else names_path(workdir)
    cached = read_json(cache_path, default=None) if use_cache else None
    default_scope = select is None
    select = select or _is_teacher
    # 指紋只算判成老師的句子（跟以前一樣，舊工作區的指紋才對得上）
    in_fp = fingerprint([[s["id"], s["text"]] for s in sentences if select(s)])
    if cached is not None:
        print("[4/找名字] 已有 名字候選.json，略過")
        dirty = False
        if default_scope and cached.get("掃描範圍") != SCAN_SCOPE:
            # 10-04 #119：舊版只掃判成老師的句子；補掃放寬的句子，新的加在最後面（不重找、不重排原本的候選）
            extra = supplement(audio_path, workdir, sentences, words, roster_path, sensitive_path, exclusion_path,
                               existing=cached.get("candidates", []), clip_dir=clip_dir)
            cached["candidates"] = cached.get("candidates", []) + extra["candidates"]
            cached["掃描範圍"] = SCAN_SCOPE
            st = cached.setdefault("統計", {})
            st["總筆數"] = len(cached["candidates"])
            st["放寬範圍補找數"] = len(extra["candidates"])
            dirty = True
            print(f"[4/找名字] 找名字範圍放寬（太短、不確定的句子也掃）：補找到 {len(extra['candidates'])} 筆，"
                  "加在最後面（原本的候選編號不變）")
        # 09-29 檢查 #7：記下是從哪些老師句子找的；之後說話者判斷或逐字稿改了，大聲提醒（不自動重算：
        # 名字候選已經接了人工覆核決定、補找的名字，自動重算會丟東西）
        if cached.get("輸入指紋") is None:
            cached["輸入指紋"] = in_fp
            dirty = True
        if dirty:
            write_json(cache_path, cached)
        if cached["輸入指紋"] != in_fp:
            msg = ("名字候選是用舊的說話者判斷／逐字稿找的，這次的不一樣：可能漏掉新判成老師的句子裡的名字"
                   "（重跑分析不會重找）。已經開始第 3 步的工作區，不要把 名字候選.json 改名重跑：重找後候選的順序會變，"
                   "名字的決定只有同一句、同一個時間、同一串字的對得回去，其他的會收起來不套用、那幾張卡變回還沒確認，"
                   "同一處比中好幾個人的決定可能落到別張卡。漏掉的名字請到第 3 步用「＋新增修改」→ 漏抓的「老師提到名字」補。"
                   "還沒開始第 3 步、或名字的決定願意全部重做，才把 名字候選.json 改名後重跑")
            print(f"⚠️ [4/找名字] {msg}")
            cached = {**cached, "輸入改過": msg}
        return cached

    t0 = time.time()
    terms = _load_terms(roster_path, sensitive_path)
    # 1024-2 #276：名冊上沒有、這一集 ② 選成學員本名的名字（`personnames.episode_names`）也比對，不寫進名冊
    terms += [{**t, "_sensitive": False} for t in extra_terms or []]

    if exclusion_path is None:
        exclusion_path = roster_path.parent / "名字排除清單.csv"
    exclusions = load_exclusion_list(exclusion_path)
    exclusion_lookup = _build_exclusion_lookup(exclusions)

    if not terms:
        print("[4/找名字] 名冊／敏感詞都是空的，沒有東西可以找")

    clip_dir = Path(clip_dir) if clip_dir else name_candidates_dir(workdir)
    clip_dir.mkdir(parents=True, exist_ok=True)

    with sf.SoundFile(str(audio_path)) as f:
        # 音檔內容延遲載入：名冊是空的、或命中全部被排除清單擋掉時完全不用碰
        audio = {"path": audio_path, "sr": f.samplerate, "total_dur": f.frames / f.samplerate, "data": None}

    owned = assign_words(sentences, words)
    candidates, excluded = _scan_sentences([s for s in sentences if select(s)], owned, terms, exclusion_lookup,
                                           audio, workdir, clip_dir, 0, annotate, True)
    if default_scope:   # 10-04 #119：放寬的句子排在後面掃
        extra = extra_scope(sentences, sentence_turn_roles(workdir))
        more, more_ex = _scan_sentences(
            [s for s in sentences if s.get("id") in extra], owned, terms, exclusion_lookup, audio, workdir, clip_dir,
            len(candidates), lambda s: {**(annotate(s) if annotate else {}), "來源": extra[s["id"]]}, True)
        candidates += more
        excluded += more_ex

    elapsed = time.time() - t0
    stats = _stats(candidates, excluded)
    if default_scope:
        stats["各來源筆數"] = _source_counts(candidates)
    result = {
        "candidates": candidates,
        "輸入指紋": in_fp,
        **({"掃描範圍": SCAN_SCOPE} if default_scope else {}),
        "已自動排除": excluded,
        "排除清單": exclusions,
        "統計": stats,
        "elapsed": round(elapsed, 1),
    }
    write_json(cache_path, result)
    print(f"[4/找名字] 完成：{len(candidates)} 筆候選，耗時 {elapsed:.1f} 秒")
    if default_scope and stats["各來源筆數"]:
        print(f"[4/找名字] 其中太短、不確定的句子與老師段落裡的不是老師句：{stats['各來源筆數']}")
    if excluded:
        print(f"[4/找名字] 已自動排除 {len(excluded)} 筆（命中「名字排除清單」）")
    print(f"[4/找名字] 讀音比對層級分布：{stats['各層級筆數']}　信心分布：{stats['信心分布']}")
    print(f"[4/找名字] 建議做法分布：{stats['各建議做法筆數']}")
    print(f"[4/找名字] 切點信心分布：{stats['切點信心分布']}")
    return result


def preview_supplement(workdir: str | Path) -> dict:
    """`bookclub inspect <工作區> 名字 --重算` 用：用現在的程式、工作區現在的資料，在放寬的句子裡重找一次名字，
    不寫任何檔（不寫名字候選.json、不寫候選音檔）。回傳 `supplement` 的結果，另加 `現有候選數`、`掃描範圍`。"""
    from bookclub.config import data_dir
    from bookclub.workdir import audio_path, merged_transcript_path, speakers_path

    workdir = Path(workdir)
    roster = data_dir() / "名冊.csv"
    cur = read_json(names_path(workdir), default=None) or {}
    existing = cur.get("candidates", [])
    base = {"現有候選數": len(existing), "掃描範圍": cur.get("掃描範圍")}
    if not roster.is_file() or not audio_path(workdir).is_file():
        return {**base, "candidates": [], "找到": [], "已自動排除": [], "多掃句數": {}, "沒辦法重算": True}
    sents = (read_json(speakers_path(workdir), default={}) or {}).get("sentences", [])
    words = (read_json(merged_transcript_path(workdir), default={}) or {}).get("words", [])
    sensitive = data_dir() / "敏感詞.csv"
    res = supplement(audio_path(workdir), workdir, sents, words, roster, sensitive if sensitive.is_file() else None,
                     existing=existing, write_clips=False)
    return {**base, **res}


def assign_words(sentences: list[dict], words: list[dict], max_gap_s: float = 0.6) -> dict[str, list[dict]]:
    """每個字分給重疊最多的句子（純函式）；落在句子之間空白的，分給 max_gap_s 內最近的一句。
    09-29 宇軒：以前只收「完全落在句子時間內」的字，句子開頭的字時間早了半秒就被丟掉（「淑芳很輕輕的說」只剩「芳很⋯」，名字漏抓）。"""
    import bisect

    ss = sorted((s for s in sentences if s.get("id") is not None), key=lambda s: s["start"])
    starts = [s["start"] for s in ss]
    out: dict[str, list[dict]] = {}
    for w in words:
        k = bisect.bisect_right(starts, w["end"])
        best, best_ov, best_gap = None, 0.0, None
        for s in ss[max(0, k - 4):k + 1]:
            ov = min(w["end"], s["end"]) - max(w["start"], s["start"])
            if ov > best_ov:
                best, best_ov = s, ov
            elif best_ov <= 0:
                gap = max(s["start"] - w["end"], w["start"] - s["end"], 0.0)
                if gap <= max_gap_s and (best_gap is None or gap < best_gap):
                    best, best_gap = s, gap
        if best is not None:
            out.setdefault(best["id"], []).append(w)
    return out


FLIP_TAG = "段落改成老師後補找"
# #309：學員段落改成老師時自動補找「建出來」的候選記這一欄（值＝那一句當時的指紋）。那一段回到學員就收掉
FLIP_FIELD = "改成老師補找"
COLLECTED = "收掉"            # 讀的時候才標在候選上（不寫檔）：不顯示、第 4 步不處理


def append_candidates(workdir: str | Path, sentence_ids: list[str], tag: str = FLIP_TAG,
                      flipped: list[str] | tuple = ()) -> int:
    """第 3 步把一段學員段落改成老師（09-29 宇軒：那段其實是老師在講話）之後，補找這幾句裡老師提到的名字，
    加在 `名字候選.json` 最後面（原本的候選編號不變，覆核決定照舊對得上）。回傳補了幾筆；還沒跑過找名字回傳 0。
    10-16 審查（#234）：掃的時候不拿鎖、掃完拿 `epcodes._auto_lock` 重讀再接上（以前讀→掃→寫整份，掃的途中
    背景補找加進去的名字會被蓋掉）。掃的途中第 1 步重跑或逐字稿改了：放棄這輪，重掃（最多 3 次）。
    `flipped`（#309）：這一步從學員段落改成老師的句子；在這些句子裡新建的候選記下來，改回學員時收掉。"""
    for _ in range(3):
        scan = scan_candidates(workdir, sentence_ids)
        if scan is None:
            return 0
        n = merge_candidates(workdir, scan, tag, flipped)
        if n is not None:
            return n
    print("⚠️ 補找名字：掃的途中名字候選或逐字稿一直在變（連 3 輪），這次沒有補上；漏抓的名字請到第 3 步用「＋新增修改」補")
    return 0


def scan_candidates(workdir: str | Path, sentence_ids: list[str]) -> dict | None:
    """在指定的句子裡比對名冊（最花時間，不拿鎖）。回傳 {candidates, 指紋}；還沒跑過找名字、沒有名冊或音檔回 None。"""
    import tempfile

    from bookclub.config import data_dir
    from bookclub.workdir import audio_path, merged_transcript_path, speakers_path

    workdir = Path(workdir)
    cur = read_json(names_path(workdir), default=None)
    roster = data_dir() / "名冊.csv"
    if cur is None or not audio_path(workdir).is_file():
        return None
    from bookclub import personnames

    # 1024-2 #276：② 選的本名不在名冊上，老師點名也要找得到（審查建議 3：本機沒有名冊、但有這種名字也照樣掃）
    extra = personnames.episode_names(workdir, on_roster={r["寫法"] for r in load_roster(roster)})
    if not roster.is_file() and not extra:
        return None
    ids = set(sentence_ids)
    sents = (read_json(speakers_path(workdir), default={}) or {}).get("sentences", [])
    words = (read_json(merged_transcript_path(workdir), default={}) or {}).get("words", [])
    fp = _scan_fingerprint(cur, sents, ids)   # 掃之前記下，接上時比對
    sensitive = data_dir() / "敏感詞.csv"
    with tempfile.TemporaryDirectory() as tmp:
        res = find_names(audio_path(workdir), workdir, sents, words, roster, sensitive if sensitive.is_file() else None,
                         select=lambda s: s.get("id") in ids, cache_path=Path(tmp) / "補找.json", use_cache=False,
                         extra_terms=extra)
    return {"candidates": res["candidates"], "指紋": fp, "句子": sorted(ids)}


def _scan_fingerprint(cur: dict, sents: list[dict], ids: set[str]) -> list:
    """名字候選檔的輸入指紋（第 1 步重跑會變）＋掃的那幾句文字（逐字稿改了會變）。"""
    return [cur.get("輸入指紋"), fingerprint([[s.get("id"), s.get("text")] for s in sents if s.get("id") in ids])]


def _same_hit(a: dict, b: dict) -> bool:
    return a.get("sentence_id") == b.get("sentence_id") and abs(a["start"] - b["start"]) < 0.05


def merge_candidates(workdir: str | Path, scan: dict, tag: str, flipped: list[str] | tuple = ()) -> int | None:
    """`scan_candidates` 的結果拿鎖接上：重讀名字候選（掃的途中別人可能改過）、去掉已經有的、加在最後面、代號對齊。
    回傳加了幾筆；掃的途中第 1 步重跑或逐字稿改了（指紋不一樣）回 None（這輪不算，要重掃）。"""
    from bookclub import epcodes
    from bookclub.workdir import speakers_path

    workdir = Path(workdir)
    with epcodes._auto_lock:
        cur = read_json(names_path(workdir), default=None)
        if cur is None:
            return 0
        sents = (read_json(speakers_path(workdir), default={}) or {}).get("sentences", [])
        if scan.get("指紋") is not None and scan["指紋"] != _scan_fingerprint(cur, sents, set(scan.get("句子") or [])):
            return None
        old = cur.get("candidates", [])
        new = [c for c in scan["candidates"] if not any(_same_hit(o, c) for o in old)]
        by_id = {s.get("id"): s for s in sents}
        kept = 0   # #309：別的補找自己也掃得到這一句（聲紋判老師）→ 那張不再算「改成老師才有的」，免得收掉後漏建
        if tag != FLIP_TAG:
            for o in old:
                if FLIP_FIELD in o and (by_id.get(o.get("sentence_id")) or {}).get("label") == "老師" \
                        and any(_same_hit(o, c) for c in scan["candidates"]):
                    del o[FLIP_FIELD]
                    kept += 1
        if new or kept:
            for c in new:
                c["補找"] = tag
                sid = c.get("sentence_id")
                if sid in set(flipped) and sid in by_id:
                    c[FLIP_FIELD] = _sentence_mark(by_id[sid])
            cur["candidates"] = old + new
            cur.setdefault("統計", {})["總筆數"] = len(cur["candidates"])
            write_json(names_path(workdir), cur)
            epcodes.sync(workdir)
        return len(new)


# ---------- #309：改成老師才補找到的名字卡，那一段回到學員就收掉 ----------
# 不從名字候選檔拿掉（名字覆核決定照第幾筆記）。「收掉」不存檔，每次讀的時候照現在的段落算，所以改回學員、併回、
# 退回上一步哪一條路都一樣；再改成老師，卡片跟原本的決定就回來。判斷不清的一律保留。

SPAN_SLACK = 0.05


def _sentence_mark(s: dict) -> str:
    from bookclub.workdir import fingerprint as data_fingerprint

    return data_fingerprint([s.get("id"), s.get("text"), s.get("start"), s.get("end")])


def collected(workdir: str | Path, candidates: list[dict], decisions: dict, turns: list[dict] | None = None) -> set[int]:
    """要收掉的候選順位（1 起算）。`candidates` 是名字候選檔原本的清單；`turns` 沒給就用現在的段落。只讀。

    要同時成立：有記「改成老師才建的」、那一句跟記的時候一樣、列著那一句的段落全部是學員、
    名字的時間沒有碰到任何老師段落或人工標的老師整段（切在一句中間之類分不清的就保留）。"""
    from bookclub import review
    from bookclub import turns as turns_mod
    from bookclub.workdir import read_json as read, speakers_path

    mine = [(i, c) for i, c in enumerate(candidates, start=1) if FLIP_FIELD in c]
    if not mine:
        return set()
    workdir = Path(workdir)
    if turns is None:
        turns = (read(turns_mod.turns_path(workdir), default={}) or {}).get("段落") or []
    sents = {s.get("id"): s for s in (read(speakers_path(workdir), default={}) or {}).get("sentences", [])}
    teacher = [(t["start"], t["end"]) for t in turns if t.get("說話者") == "老師"]
    teacher += [(m["start"], m["end"]) for m in review.load_decisions(workdir)["人工名字"] if m.get("老師整段")]
    out = set()
    for i, c in mine:
        sid = c.get("sentence_id")
        if sid not in sents or c[FLIP_FIELD] != _sentence_mark(sents[sid]):
            continue
        owners = [t for t in turns if sid in (t.get("句子") or [])]
        if not owners or any(t.get("說話者") in (None, "老師") for t in owners):
            continue
        a, b = (decisions.get(str(i)) or {}).get("改過的起訖") or (c["start"], c["end"])
        if any(min(b, e) - max(a, s) > SPAN_SLACK for s, e in teacher):
            continue
        out.add(i)
    return out


def mark_collected(workdir: str | Path, candidates: list[dict], decisions: dict) -> list[dict]:
    """收掉的候選加上 `收掉`（回傳新清單，順位不變）。"""
    gone = collected(workdir, candidates, decisions)
    return [{**c, COLLECTED: True} if i in gone else c for i, c in enumerate(candidates, start=1)] if gone else candidates


def collect_preview(workdir: str | Path, turns_after: list[dict]) -> list[str]:
    """段落變成 `turns_after` 的話，會收掉哪幾張「人做過決定」的名字卡：確認視窗用的話（只寫時間、類型、選過什麼，
    不寫卡片裡的字）。只讀。"""
    from bookclub import nameplan, review
    from bookclub.workdir import fmt_time, names_path

    workdir = Path(workdir)
    raw = (read_json(names_path(workdir), default=None) or {}).get("candidates", [])
    if not any(FLIP_FIELD in c for c in raw):
        return []
    decisions = read_json(review.name_decisions_path(workdir), default={}) or {}
    newly = collected(workdir, raw, decisions, turns_after) - collected(workdir, raw, decisions)
    if not newly:
        return []
    eff = review.effective_name_candidates(workdir, raw, decisions)
    shown = review.card_decisions(eff, decisions)
    cards = review.card_of(eff)
    by_card: dict[str, list[int]] = {}
    for i in sorted(newly):
        by_card.setdefault(cards.get(str(i), str(i)), []).append(i)
    out = []
    for ids in by_card.values():
        ds = [shown.get(str(i)) or {} for i in ids]
        did = []
        hows = [d["做法"] for d in ds if d.get("做法") and d["做法"] != nameplan.WHOLE]
        if hows:
            did.append(f"做法選了「{hows[0]}」")
        tags = sorted({t for d in ds for t in d.get("tags") or []})
        did += [f"標了「{t}」" for t in tags]
        for field, word in (("改稿", "改過要念的字"), ("整句起訖", "改過重念範圍"), ("改過的起訖", "改過時間"),
                            ("選的人", "改選過是誰"), ("note", "寫過備註"), ("已確認", "按過確認")):
            if any(d.get(field) for d in ds):
                did.append(word)
        if not did:
            continue
        line = f"{fmt_time(eff[ids[0] - 1]['start'])} 的「老師提到名字」名字卡（{'、'.join(did)}）"
        if any((decisions.get(str(i)) or {}).get("排除的詞") for i in ids):
            line += "：排除清單裡這張卡加的詞會一起拿掉，之後再改成老師，這張卡回到未決定"
        out.append(line)
    return out


def settle_collected(workdir: str | Path) -> None:
    """段落改過之後呼叫：收掉的卡裡有自己加進排除清單的詞 → 照「取消不是名字」的規則拿掉那個詞、標記取消、回到未確認。
    清單原本就有的詞（那張卡沒記 `排除的詞`）不動。"""
    from bookclub import review, undo
    from bookclub.workdir import names_path

    workdir = Path(workdir)
    raw = (read_json(names_path(workdir), default=None) or {}).get("candidates", [])
    if not any(FLIP_FIELD in c for c in raw):
        return
    with undo.lock, review._lock:
        path = review.name_decisions_path(workdir)
        decisions = read_json(path, default={}) or {}
        gone = collected(workdir, raw, decisions)
        terms = {decisions[str(i)]["排除的詞"] for i in gone if (decisions.get(str(i)) or {}).get("排除的詞")}
        if not terms:
            return
        from bookclub.server import _remove_exclusion

        for term in terms:
            _remove_exclusion(term)
        for i in gone:
            d = decisions.get(str(i))
            if d is None or raw[i - 1].get("matched_text") not in terms:
                continue
            d["tags"] = [t for t in d.get("tags") or [] if t not in undo.NOT_NAME]
            d["已確認"] = False
            d.pop("排除的詞", None)
        write_json(path, decisions)
