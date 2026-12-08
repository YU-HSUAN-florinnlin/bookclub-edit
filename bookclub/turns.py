"""段落分析（第 1 步之後、第 3 步之前，電腦自動跑；宇軒 09-25 提議）。

讀書會的對話結構：老師講一段、學員分享一段，可能來回幾次，老師再點下一位
（或下一位學員自己舉手）。逐句校對 110 句太累，改成**一段一段**確認：

1. **看文字切段落**：整支逐字稿交給 Claude（`claude -p`）讀，依對話脈絡判斷
   每一段是老師還是學員、什麼時候換人、哪幾段是同一位學員、老師有沒有點名
2. **看聲音認人**：學員的每一段整段抽聲紋（比單句長，分群比較準），分群出
   「學員 1、學員 2⋯⋯」
3. **名字線索**：學員開口前，老師最後一句提到的名冊名字，當作那位學員代號的建議

產出 `校對/段落.json`，給網頁第 3 步：段落時間表 → 學員換成哪個英文名 → 逐段確認逐字稿。

可行性測試（`compare_with_voice`）：文字判斷「老師／學員」時**不給**聲音判斷
的結果，再跟聲紋的判斷比，看只看文字能對幾成。
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
import time
from pathlib import Path

import numpy as np

from bookclub import workdir as wd

CHUNK_LINES = 220        # 每次交給 Claude 的句數（約 8–10 分鐘）
OVERLAP_LINES = 20       # 前後塊重疊的句數，接縫處用前一塊的判斷
PARALLEL_CALLS = 8       # 同時送給 Claude 的塊數（每塊各自獨立判斷；09-26 從 4 改 8：第一堂 8 塊一次送完，不用等第二輪）
MAX_EMB_S = 30.0         # 每段最多取 30 秒抽聲紋
MIN_EMB_S = 1.5          # 短於這個秒數的段落不抽聲紋（歸到最像的學員，標「猜的」）
VOICE_DISTANCE_T = 0.5   # 段落層級聲紋分群門檻（比逐句的 0.6 嚴一點：整段的聲紋比較穩）


def turns_path(workdir: Path) -> Path:
    return workdir / "校對" / "段落.json"


def text_turns_path(workdir: Path) -> Path:
    """段落分析的文字那一半（Claude 的判斷）快取：存在就不再呼叫 Claude。"""
    return workdir / "校對" / "段落_文字.json"


def text_chunks_dir(workdir: Path) -> Path:
    """10-03 第九批（#9）：段落分析逐塊的暫存（每一塊成功就存一個檔），整份做完就清掉。"""
    return workdir / "校對" / "段落_文字_分塊"


# ---------- 文字判斷（Claude） ----------

PROMPT = """你在協助剪輯一支讀書會的錄影。老師帶領，學員輪流分享或提問；通常是老師講一段、學員講一段，可能來回幾次，老師再點下一位學員，或下一位學員自己接話。

下面是逐字稿，每行格式：「行號|時間|文字」。語音轉文字有錯字，也沒有標誰在說話。請只根據文字內容與對話脈絡，把逐字稿切成「同一個人連續說話」的段落。

判斷線索：老師會帶讀、講解、提問、點名（「Bella，妳要不要分享」「下一位」「謝謝某某」）、回應學員；學員會分享自己的經驗、回答老師、提問、說「謝謝老師」。一段學員分享結束後，老師通常會回應。

特別注意：**老師帶冥想引導**（例如「吸氣⋯⋯吐氣」「把注意力帶回呼吸」「感覺身體」、有很多停頓的引導語）或**帶讀、導讀書本內容**時，整段都是老師，不是學員——中間不要切出學員段落，除非文字明確顯示有學員開口（例如老師問「有人想分享嗎」之後有人回應）。

規則：
- 每一行都要屬於一個段落，段落照行號順序、不重疊、不遺漏
- 說話者只能是「老師」或「學員」；學員段落再給一個「學員編號」：同一位學員在前後段落（例如回答老師的追問）用同一個編號；看得出是新的一位學員就用新編號；不確定就用新編號
- 很短的附和（「嗯」「對」「好」）如果夾在老師的話中間，就併進老師的段落
- 老師點到名字時，把名字寫在「老師點名」
- 每一段標「內容類型」：冥想引導、導讀、講解、提問與回應、學員分享、其他

只輸出 JSON，不要其他文字，格式：
{"段落":[{"起":起始行號,"迄":結束行號,"說話者":"老師或學員","學員編號":"S1 或 null","內容類型":"冥想引導／導讀／講解／提問與回應／學員分享／其他","換人依據":"一句話說明為什麼在這裡換人","老師點名":"名字或 null","信心":"高/中/低"}]}
"""


def format_lines(sentences: list[dict], offset: int = 0) -> str:
    return "\n".join(f"{offset + i}|{wd.fmt_time(s['start'])[3:] if s['start'] < 3600 else wd.fmt_time(s['start'])}|{s['text']}"
                     for i, s in enumerate(sentences))


def call_claude(prompt: str, model: str, timeout_s: int = 600) -> str:
    from bookclub.system_info import find_claude

    exe = find_claude()   # 10-02 第七批（B3）：跟 doctor 同一個找法（PATH 沒有就找 ~/.local/bin/claude）
    if not exe:
        raise RuntimeError("找不到 claude 指令（PATH 和 ~/.local/bin 都沒有）；先用 bookclub doctor 確認 Claude Code 裝好、登入過")
    r = subprocess.run([exe, "-p", "--model", model], input=prompt, capture_output=True, text=True,
                       timeout=timeout_s)
    if r.returncode != 0:
        raise RuntimeError(f"claude -p 失敗：{r.stderr.strip()[:300]}")
    return r.stdout


def parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("Claude 沒有回傳 JSON")
    return json.loads(m.group(0))


def normalize_turns(raw: list[dict], lo: int, hi: int) -> list[dict]:
    """把 Claude 回的段落整理成 [lo, hi] 行號之間不重疊、不遺漏的段落（純函式）。"""
    turns = sorted((t for t in raw if isinstance(t.get("起"), int) and isinstance(t.get("迄"), int)),
                   key=lambda t: t["起"])
    out, pos = [], lo
    for t in turns:
        a, b = max(t["起"], pos), min(t["迄"], hi)
        if b < a:
            continue
        if a > pos and out:          # 有漏掉的行：併進前一段
            out[-1]["迄"] = a - 1
        elif a > pos:
            a = pos
        out.append({**t, "起": a, "迄": b})
        pos = b + 1
        if pos > hi:
            break
    if out and pos <= hi:
        out[-1]["迄"] = hi
    return out


def chunk_ranges(n: int, size: int = CHUNK_LINES, overlap: int = OVERLAP_LINES) -> list[tuple[int, int]]:
    """把 n 行切成 [(start, end), ...]（end 不含），相鄰兩塊重疊 overlap 行（純函式）。"""
    out, start = [], 0
    while start < n:
        end = min(n, start + size)
        out.append((start, end))
        if end >= n:
            break
        start = end - overlap
    return out


def stitch_chunks(chunks: list[list[dict]]) -> list[dict]:
    """依順序把每一塊的段落接起來：重疊區用前一塊的判斷，這一塊從接縫之後開始（純函式）。"""
    all_turns: list[dict] = []
    for chunk in chunks:
        if all_turns:
            seam = all_turns[-1]["迄"]
            chunk = [dict(t) for t in chunk if t["迄"] > seam]
            if chunk:
                chunk[0]["起"] = max(chunk[0]["起"], seam + 1)
        all_turns.extend(chunk)
    return all_turns


# 10-03 第九批（#9）：某一塊沒成功（格式壞掉、回空、claude -p 出錯或逾時，多半是同時送太多被限流）時，
# 照這個間隔重送：以前只等 5 秒重送一次，兩小時影片 8 塊同時送被限流，整份作廢。全部試完約 1.5 分鐘還不行才算失敗。
RETRY_WAITS_S = (5, 20, 60)   # 測試改成 (0, 0, 0)


def _span_time(sentences: list[dict], a: int, b: int) -> str:
    """第 a 到第 b 行在原片幾分到幾分（只寫時間，不寫逐字稿文字）。"""
    if not sentences:
        return "?"
    a, b = max(0, min(a, len(sentences) - 1)), max(0, min(b, len(sentences) - 1))
    return f"{wd.fmt_time(sentences[a]['start'])}–{wd.fmt_time(sentences[b].get('end', sentences[b]['start']))}"


def turn_gaps(turns: list[dict], n: int) -> list[tuple[int, int]]:
    """第 0 到第 n-1 行裡，沒有屬於任何段落的行 → [(起, 迄), ...]（純函式）。"""
    covered = [False] * n
    for t in turns:
        a, b = t.get("起"), t.get("迄")
        if not isinstance(a, int) or not isinstance(b, int):
            continue
        for i in range(max(0, a), min(n - 1, b) + 1):
            covered[i] = True
    gaps, i = [], 0
    while i < n:
        if covered[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and not covered[j + 1]:
            j += 1
        gaps.append((i, j))
        i = j + 1
    return gaps


def check_turns_cover(turns: list[dict], sentences: list[dict]) -> None:
    """10-03 第八批（#4）：每一句都要屬於某一段；有缺口就丟例外，寫哪幾行、原片幾分到幾分。"""
    gaps = turn_gaps(turns, len(sentences))
    if gaps:
        where = "、".join(f"第 {a}–{b} 行（原片 {_span_time(sentences, a, b)}）" for a, b in gaps[:5])
        more = f" 等 {len(gaps)} 處" if len(gaps) > 5 else ""
        raise ValueError(f"段落分析有缺口：{where}{more} 不屬於任何段落")


class TurnChunksFailed(ValueError):
    """段落分析有幾塊重送完還是沒成功（成功的那幾塊已經存下來，重跑只送沒成功的）。"""


def _chunk_fingerprint(lines: str) -> str:
    """這一塊要送的逐字稿的指紋（sha1）：逐字稿改過（重新轉文字）就對不上，不沿用舊的那一塊。檔案裡不存原文。"""
    import hashlib

    return hashlib.sha1(lines.encode("utf-8")).hexdigest()


def _chunk_file(cache_dir: Path, start: int, end: int) -> Path:
    return Path(cache_dir) / f"{start:05d}-{end - 1:05d}.json"


def _chunk_ok(chunk: list[dict], start: int, end: int) -> bool:
    """這一塊的段落有東西、而且蓋到這一塊的頭尾（第八批 #4 的規則）。"""
    return bool(chunk) and chunk[0].get("起") == start and chunk[-1].get("迄") == end - 1


def _load_chunk(cache_dir: Path | None, start: int, end: int, n: int, model: str, fp: str) -> list[dict] | None:
    """存下來的這一塊：行號範圍、總句數、模型、指紋都對得上，而且沒有缺口才沿用；不然回 None（重新送）。"""
    if cache_dir is None:
        return None
    try:
        data = wd.read_json(_chunk_file(cache_dir, start, end))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if (data.get("起"), data.get("迄"), data.get("句數"), data.get("模型"), data.get("指紋")) != (start, end - 1, n, model, fp):
        return None
    chunk = data.get("段落")
    return [dict(t) for t in chunk] if isinstance(chunk, list) and _chunk_ok(chunk, start, end) else None


def text_turns(sentences: list[dict], model: str, log=print, workers: int = PARALLEL_CALLS,
               call=None, cache_dir: str | Path | None = None, sleep=None) -> list[dict]:
    """整支逐字稿分塊交給 Claude，**同時送出**（預設 8 塊一起），全部回來再依順序接起來。

    每一塊各自獨立判斷，所以可以平行；訂閱方案限制同時呼叫數時會自動排隊，最慢就是一塊一塊跑。
    學員編號加上塊的前綴（C0-S1），跨塊的同一人交給聲紋判斷。call 可以換成假的（測試用）。

    10-03 第九批（#9）：
    - 某一塊沒成功就照 `RETRY_WAITS_S`（5、20、60 秒）等一下再送，全部試完還不行，這一塊才算失敗
    - 給了 cache_dir：每一塊成功就存一個檔；下次重跑，存下來而且對得上的塊直接沿用，只送沒成功的
    - 有塊失敗時，其他塊照樣跑完、存檔，最後丟 `TurnChunksFailed`，寫幾塊沒成功、第一個原因
    """
    from concurrent.futures import ThreadPoolExecutor

    call = call or call_claude
    sleep = sleep or time.sleep
    ranges = chunk_ranges(len(sentences))
    n = len(sentences)
    cache = Path(cache_dir) if cache_dir is not None else None

    def one(k: int) -> list[dict]:
        start, end = ranges[k]
        t0 = time.time()
        lines = format_lines(sentences[start:end], start)
        fp = _chunk_fingerprint(lines)
        chunk = _load_chunk(cache, start, end, n, model, fp)
        if chunk is not None:
            log(f"[段落] 第 {k + 1}／{len(ranges)} 塊（{start}–{end - 1} 行）：沿用上次存下的結果，{len(chunk)} 段")
        else:
            tries = len(RETRY_WAITS_S) + 1
            for attempt in range(1, tries + 1):
                try:
                    raw = parse_json(call(PROMPT + "\n逐字稿：\n" + lines, model))
                    raw_turns = raw.get("段落", []) if isinstance(raw, dict) else []
                    chunk = normalize_turns(raw_turns if isinstance(raw_turns, list) else [], start, end - 1)
                    # 10-03 第八批（#4）：格式對、內容空（或沒蓋到這一塊頭尾）也算這一塊失敗，跟格式壞掉一樣重送
                    if not _chunk_ok(chunk, start, end):
                        raise ValueError(f"Claude 回的段落是空的（第 {k + 1} 塊，{start}–{end - 1} 行，"
                                         f"原片 {_span_time(sentences, start, end - 1)}）")
                    break
                except (ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    if attempt == tries:
                        raise
                    wait_s = RETRY_WAITS_S[attempt - 1]
                    log(f"⚠️ [段落] 第 {k + 1}／{len(ranges)} 塊沒成功（{type(exc).__name__}），"
                        f"{wait_s} 秒後重送（第 {attempt}／{len(RETRY_WAITS_S)} 次重送）")
                    sleep(wait_s)
            if cache is not None:
                wd.write_json(_chunk_file(cache, start, end),
                              {"起": start, "迄": end - 1, "句數": n, "模型": model, "指紋": fp,
                               "秒": round(time.time() - t0), "段落": chunk})
            log(f"[段落] 第 {k + 1}／{len(ranges)} 塊（{start}–{end - 1} 行）：{len(chunk)} 段，{time.time() - t0:.0f} 秒")
        for t in chunk:
            if t.get("學員編號"):
                t["學員編號"] = f"C{k}-{t['學員編號']}"
        return chunk

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(one, k) for k in range(len(ranges))]
    chunks, failed = [], []
    for k, f in enumerate(futures):
        exc = f.exception()
        if exc is None:
            chunks.append(f.result())
        elif isinstance(exc, (ValueError, RuntimeError, subprocess.TimeoutExpired)):
            failed.append((k, exc))
        else:
            raise exc
    if failed:
        k0, e0 = failed[0]
        saved = f"，成功的 {len(ranges) - len(failed)} 塊已存下，重跑只送沒成功的" if cache is not None else ""
        raise TurnChunksFailed(f"{len(failed)}／{len(ranges)} 塊重送 {len(RETRY_WAITS_S)} 次還是沒成功{saved}。"
                               f"第一個原因：{e0}") from e0
    out = stitch_chunks(chunks)
    check_turns_cover(out, sentences)
    return out


def get_text_turns(workdir: str | Path, sentences: list[dict], *, model: str | None = None, log=print,
                   call=None) -> dict:
    """段落分析的文字那一半：`校對/段落_文字.json` 存在（而且句數對得上）就直接用，不然呼叫 Claude 再存檔。

    回傳 {"段落": [{起, 迄, 說話者, 學員編號, 內容類型, …, 句子: [句子 id]}], "句數", "模型", "文字判斷秒"}。
    sentences 只用到 id／start／text，轉文字的句子或認老師之後的句子都可以（兩者順序、id 一樣）。"""
    workdir = Path(workdir).expanduser()
    path = text_turns_path(workdir)
    cached = wd.read_json(path)
    if cached and cached.get("句數") == len(sentences):
        gaps = turn_gaps(cached.get("段落") or [], len(sentences))
        if not gaps:
            log(f"[段落] 已有 {path.name}（{len(cached['段落'])} 段），不再呼叫 Claude")
            return cached
        # 10-03 第八批（#4）：舊檔有缺口（某一塊當初回空）就不沿用，重新送
        log(f"⚠️ [段落] {path.name} 有 {len(gaps)} 處缺口（第一處：第 {gaps[0][0]}–{gaps[0][1]} 行），"
            "不沿用，重新交給 Claude")
    if model is None:
        from bookclub.config import load_settings

        model = load_settings().claude_models.turns
    log(f"[段落] {len(sentences)} 句，交給 Claude（{model}）只看文字切段落...")
    t0 = time.time()
    chunks_dir = text_chunks_dir(workdir)
    raw = text_turns(sentences, model, log, call=call, cache_dir=chunks_dir)
    for t in raw:
        t["句子"] = [s["id"] for s in sentences[t["起"]:t["迄"] + 1]]
    data = {"段落": raw, "句數": len(sentences), "模型": model, "文字判斷秒": round(time.time() - t0)}
    wd.write_json(path, data)
    _clear_chunks(chunks_dir)
    return data


def _clear_chunks(chunks_dir: Path) -> None:
    """整份存好之後，清掉逐塊的暫存（只清這個資料夾裡 text_turns 寫的 `NNNNN-NNNNN.json`，別的檔不動）。
    清掉是為了「想讓 Claude 重判就把 段落_文字.json 改名」照舊有效，不會撿回舊的塊。"""
    if not chunks_dir.is_dir():
        return
    for f in chunks_dir.iterdir():
        if re.fullmatch(r"\d{5}-\d{5}\.json", f.name):
            f.unlink(missing_ok=True)
    try:
        chunks_dir.rmdir()
    except OSError:
        pass   # 裡面還有別的檔：留著


# ---------- 文字修正聲紋判斷（09-25 宇軒：冥想引導、導讀整段算老師） ----------

def calm_turns(text: dict) -> list[dict]:
    """冥想引導、導讀的段落（聲紋在這兩種段落不可靠）。"""
    return [t for t in text.get("段落", []) if t.get("內容類型") in VOICE_UNRELIABLE]


def correct_labels(sentences: list[dict], text: dict) -> dict:
    """落在冥想引導、導讀段落裡、聲紋判成非老師的句子改成老師（就地修改，純函式）。

    原本的聲紋判斷存在 `聲紋判斷`，第一次修正時記下、之後不動，所以重複執行結果一樣；
    文字結果改了（例如重跑段落分析），沒被新結果涵蓋的句子會還原成聲紋判斷。
    每句加 `判斷依據`：「聲紋」或「文字：冥想引導／導讀」。回傳統計與冥想導讀的時間區域。"""
    kind_of: dict[str, str] = {}
    for t in calm_turns(text):
        for sid in t.get("句子", []):
            kind_of[sid] = t["內容類型"]
    n = secs = 0.0
    for s in sentences:
        voice = s.setdefault("聲紋判斷", s.get("label"))
        kind = kind_of.get(s.get("id"))
        if kind and voice != "老師":
            s["label"] = "老師"
            s["判斷依據"] = f"文字：{kind}"
            n += 1
            secs += s["end"] - s["start"]
        else:
            s["label"] = voice
            s["判斷依據"] = "聲紋"
    by_id = {s["id"]: s for s in sentences}
    regions = []
    for t in calm_turns(text):
        ss = [by_id[i] for i in t.get("句子", []) if i in by_id]
        if ss:
            regions.append([round(ss[0]["start"], 3), round(ss[-1]["end"], 3)])
    return {"改成老師句數": int(n), "改成老師秒數": round(secs, 1), "冥想導讀段數": len(regions),
            "冥想導讀秒數": round(sum(e - s for s, e in regions), 1), "冥想導讀區域": regions}


# ---------- 學員段落開頭其實是老師（#300） ----------

HEAD_TEACHER_MIN_S = 2.0    # 開頭連續聲紋判老師的句子至少這麼多秒（一兩個字的誤判不算）
HEAD_TEACHER_SIM = 0.7      # 這些句子跟老師聲紋中心的相似度每一句都要到這麼高
HEAD_REST_NOT_TEACHER = 0.7  # 這些句子後面，聲紋判得出老師／不是老師的句子裡，不是老師的要占這麼多


def _voice(s: dict) -> str | None:
    return s.get("聲紋判斷", s.get("label"))


def trim_teacher_heads(turns: list[dict], by_id: dict[str, dict]) -> list[dict]:
    """學員段落最前面連續幾句聲紋明明是老師，起點往後推、那幾句還給前一個老師段落（純函式，就地改 turns，#300）。

    起因：文字判斷看到老師點名、下一句像回答，就把起點切在那一句，但那一句其實還是老師在講（第二堂實例：
    聲紋相似度 0.81，整段 34 句只有這一句像老師，整段投票是學員，沒人注意到）。聲音原本只用來分群、整段投票，
    不修起點。宇軒 10-26 選自動修正：學員沒抓出來的聲音，老師最後會聽、用「新增修改」補；起點要人工抓時間更累。
    條件（保守）：前一段是老師而且緊接著；這一段還沒確認、校對稿沒人改過；開頭連續的老師聲紋句每句相似度都夠高、
    合計夠長；後面的句子大多聲紋是不是老師。回傳每一處改了什麼（段落、移走的句數、秒數）。"""
    changes = []
    for i, t in enumerate(turns):
        who = t.get("說話者") or t.get("文字判斷")
        prev = turns[i - 1] if i else None
        if prev is None or who == "老師" or (prev.get("說話者") or prev.get("文字判斷")) != "老師":
            continue
        if abs(prev["end"] - t["start"]) > 0.5 or t.get("已確認") or t.get("校對稿") not in (None, t.get("原文")):
            continue
        if t.get("說話者是人改的") or t.get("句尾切點") or t.get("手動標記") or t.get("人工新增"):
            continue   # 人標過、改過說話者、切在句子中間的段落不動（審查：I／O 標記就是用來救聲紋判老師的學員）
        ss = [by_id[k] for k in t.get("句子") or [] if k in by_id]
        if ss and abs(float(t["start"]) - float(ss[0]["start"])) > 0.05:
            continue   # 起點跟第一句的開頭對不上＝人改過起訖
        run = []
        for x in ss:
            if _voice(x) == "老師" and float(x.get("sim") or 0) >= HEAD_TEACHER_SIM:
                run.append(x)
            else:
                break
        secs = sum(x["end"] - x["start"] for x in run)
        rest = ss[len(run):]
        if not run or not rest or secs < HEAD_TEACHER_MIN_S:
            continue
        judged = [x for x in rest if _voice(x) in ("老師", "不是老師")]
        if not judged or sum(1 for x in judged if _voice(x) == "不是老師") / len(judged) < HEAD_REST_NOT_TEACHER:
            continue
        moved = "".join(x["text"] for x in run)
        if prev.get("校對稿") in (None, prev.get("原文")):
            prev["校對稿"] = (prev.get("原文") or "") + moved
        prev["原文"] = (prev.get("原文") or "") + moved
        prev["句子"] = list(prev.get("句子") or []) + [x["id"] for x in run]
        prev["end"] = run[-1]["end"]
        t["句子"] = [x["id"] for x in rest]
        t["start"] = rest[0]["start"]
        t["原文"] = "".join(x["text"] for x in rest)
        if "校對稿" in t:
            t["校對稿"] = t["原文"]
        t["起點修正"] = {"移給前一段句數": len(run), "秒數": round(secs, 1)}
        changes.append({"段落": t["id"], "句數": len(run), "秒數": round(secs, 1)})
    return changes


def repair_teacher_heads(workdir: str | Path, log=print) -> list[dict]:
    """舊工作區（匯入的、第 1 步已跑完的）第一次開第 3 步時補做一次 `trim_teacher_heads`，之後不再動
    （`起點自動修正` 記號），人自己改回去的起點不會被改掉。"""
    workdir = Path(workdir)
    with _lock:
        data = wd.read_json(turns_path(workdir))
        if not data or not data.get("段落") or data.get("起點自動修正"):
            return []
        sp = wd.read_json(wd.speakers_path(workdir)) or {}
        changes = trim_teacher_heads(data["段落"], {x["id"]: x for x in sp.get("sentences", [])})
        data["起點自動修正"] = True
        if changes:
            _recount_people(data)
        wd.write_json(turns_path(workdir), data)
    if changes:
        log(f"[段落] 學員段落開頭其實是老師，起點已往後推：{'、'.join(c['段落'] + '（' + str(c['秒數']) + ' 秒）' for c in changes)}")
    return changes


# ---------- 聲音認人 ----------

def cluster_turns(embs: np.ndarray, durs: list[float]) -> list[int]:
    """段落層級聲紋分群，回傳每段的群編號（依總秒數排，0 起算）（純函式）。"""
    from scipy.cluster.hierarchy import fcluster, linkage

    if len(embs) == 1:
        return [0]
    ids = fcluster(linkage(embs, method="average", metric="cosine"), t=VOICE_DISTANCE_T, criterion="distance")
    secs: dict[int, float] = {}
    for c, d in zip(ids, durs):
        secs[int(c)] = secs.get(int(c), 0.0) + d
    order = {c: i for i, c in enumerate(sorted(secs, key=lambda c: -secs[c]))}
    return [order[int(c)] for c in ids]


# ---------- 串起來 ----------

def build_turns(workdir: str | Path, *, model: str | None = None, roster_path: str | Path | None = None,
                log=print, text: dict | None = None) -> dict:
    """`bookclub run turns`：文字切段落（有 `段落_文字.json` 就沿用）＋聲音認人＋名字線索，寫出 `校對/段落.json`。

    `bookclub run analyze` 會先把文字那一半跑完（跟認老師同時跑），這裡只補聲音認人（約 13 秒）。"""
    from bookclub import names
    from bookclub.config import data_dir
    from bookclub.refpick import _l2norm, _load_embed_model, cosine

    workdir = Path(workdir).expanduser()
    speakers = wd.read_json(wd.speakers_path(workdir))
    if not speakers:
        raise FileNotFoundError(f"找不到 {wd.speakers_path(workdir)}，先跑 `bookclub run analyze`。")
    sents = speakers["sentences"]
    text = text or get_text_turns(workdir, sents, model=model, log=log)
    raw_turns = text["段落"]
    model = text.get("模型") or model
    text_s = text.get("文字判斷秒") or 0

    roster = names.load_roster(Path(roster_path).expanduser() if roster_path else data_dir() / "名冊.csv")
    turns = []
    for i, t in enumerate(raw_turns):
        ss = sents[t["起"]:t["迄"] + 1]
        turns.append({
            "id": f"T{i + 1:03d}", "start": ss[0]["start"], "end": ss[-1]["end"],
            "句子": [s["id"] for s in ss], "文字判斷": t["說話者"], "文字學員編號": t.get("學員編號"),
            "換人依據": t.get("換人依據"), "老師點名": t.get("老師點名"), "信心": t.get("信心"),
            "內容類型": t.get("內容類型"),
            "原文": "".join(s["text"] for s in ss),
            "聲音判斷": _voice_role(ss),
        })

    for c in trim_teacher_heads(turns, {x["id"]: x for x in sents}):
        log(f"[段落] {c['段落']} 開頭 {c['秒數']} 秒聲紋是老師，起點往後推（#300）")
    # 聲音認人：文字判斷為學員的段落，整段抽聲紋分群
    t1 = time.time()
    from pyannote.core import Segment

    inference = _load_embed_model()
    audio = str(wd.audio_path(workdir))
    center = np.array(speakers.get("cluster_info", {}).get("老師聲紋中心") or [])
    stu = [t for t in turns if t["文字判斷"] == "學員"]
    embs, durs, idx = [], [], []
    for k, t in enumerate(stu):
        segs = [s for s in sents if s["id"] in set(t["句子"]) and s["end"] - s["start"] >= 0.8]
        pieces, total = [], 0.0
        for s in segs:
            if total >= MAX_EMB_S:
                break
            pieces.append(_l2norm(inference.crop(audio, Segment(s["start"], s["end"])).reshape(-1)) * (s["end"] - s["start"]))
            total += s["end"] - s["start"]
        if total >= MIN_EMB_S:
            e = _l2norm(np.sum(pieces, axis=0))
            embs.append(e); durs.append(total); idx.append(k)
            if center.size:
                t["跟老師聲紋相似度"] = round(cosine(e, center), 3)
    groups = cluster_turns(np.stack(embs), durs) if embs else []
    for k, g in zip(idx, groups):
        stu[k]["學員"] = f"學員{g + 1}"
    for k, t in enumerate(stu):
        if "學員" not in t:
            t["學員"] = "學員?"
            t["學員是猜的"] = True
    voice_s = time.time() - t1

    # 名字線索：學員段落前一段是老師、老師點名了誰
    by_person: dict[str, dict] = {}
    for i, t in enumerate(turns):
        if t["文字判斷"] != "學員":
            t["說話者"] = "老師"
            continue
        t["說話者"] = t["學員"]
        p = by_person.setdefault(t["學員"], {"秒數": 0.0, "段數": 0, "點名線索": {}, "代號": None})
        p["秒數"] += t["end"] - t["start"]
        p["段數"] += 1
        prev = turns[i - 1] if i else None
        called = (prev or {}).get("老師點名") or t.get("老師點名")
        if called:
            code = next((r["代號"] for r in roster if r["寫法"] in called or called in r["寫法"]), None)
            key = code or called
            p["點名線索"][key] = p["點名線索"].get(key, 0) + 1
    for p in by_person.values():
        p["秒數"] = round(p["秒數"], 1)
        if p["點名線索"]:
            best = max(p["點名線索"].items(), key=lambda kv: kv[1])[0]
            p["建議代號"] = best if any(r["代號"] == best for r in roster) else None

    for t in turns:
        t.update({"校對稿": t["原文"], "已確認": False, "校對秒數": None})

    data = {
        "段落": turns,
        "學員": dict(sorted(by_person.items(), key=lambda kv: -kv[1]["秒數"])),
        "比對": {**compare_with_voice(turns), **same_person_agreement(turns)},
        "起點自動修正": True,
        "統計": {"段落數": len(turns), "學員段落數": len(stu), "學員人數": len(by_person),
                "文字判斷秒": round(text_s), "聲紋分群秒": round(voice_s), "模型": model},
    }
    wd.write_json(turns_path(workdir), data)
    c = data["比對"]
    log(f"[段落] 完成：{len(turns)} 段（學員 {len(stu)} 段、{len(by_person)} 位）；"
        f"只看文字判斷老師／學員，跟聲紋一致 {c['一致比例']:.0%}（以秒數計）→ {turns_path(workdir)}")
    return data


def _voice_role(ss: list[dict]) -> str:
    """這段的聲紋判斷：依秒數多數決（老師／學員／不確定）。用原本的聲紋判斷，不用文字修正過的。"""
    secs = {"老師": 0.0, "學員": 0.0, "不確定": 0.0}
    for s in ss:
        lab = s.get("聲紋判斷", s["label"])
        k = "老師" if lab == "老師" else "學員" if lab == "不是老師" else "不確定"
        secs[k] += s["end"] - s["start"]
    return max(secs, key=secs.get)


def same_person_agreement(turns: list[dict]) -> dict:
    """同一塊裡的學員段落兩兩比：文字說「同一人」跟聲紋分群說「同一人」一致的比例（純函式）。"""
    stu = [t for t in turns if t["文字判斷"] == "學員" and t.get("文字學員編號") and not t.get("學員是猜的")]
    agree = total = 0
    for i in range(len(stu)):
        for j in range(i + 1, len(stu)):
            a, b = stu[i], stu[j]
            if a["文字學員編號"].split("-")[0] != b["文字學員編號"].split("-")[0]:
                continue
            total += 1
            agree += (a["文字學員編號"] == b["文字學員編號"]) == (a["學員"] == b["學員"])
    return {"同一人判斷一致比例": round(agree / total, 3) if total else None, "同一人比對組數": total}


VOICE_UNRELIABLE = ("冥想引導", "導讀")   # 09-25 宇軒試聽：老師帶冥想、導讀時語氣沉穩、音質不同，聲紋會誤判成學員


def compare_with_voice(turns: list[dict]) -> dict:
    """文字判斷（老師／學員）跟聲紋判斷比，以秒數計算一致比例（純函式）。

    冥想引導、導讀的段落不列入比對：聲紋在這兩種段落不可靠（09-25 第一堂 17 段聲紋判成學員、
    文字判成老師的地方，宇軒聽過全部是老師）。"""
    agree = total = 0.0
    kinds = {"文字老師聲紋學員": 0.0, "文字學員聲紋老師": 0.0, "聲紋不確定": 0.0, "冥想導讀不比對": 0.0}
    for t in turns:
        d = t["end"] - t["start"]
        if t.get("內容類型") in VOICE_UNRELIABLE:
            kinds["冥想導讀不比對"] += d
            continue
        v = t["聲音判斷"]
        if v == "不確定":
            kinds["聲紋不確定"] += d
            continue
        total += d
        if v == t["文字判斷"]:
            agree += d
        elif t["文字判斷"] == "老師":
            kinds["文字老師聲紋學員"] += d
        else:
            kinds["文字學員聲紋老師"] += d
    return {"一致比例": round(agree / total, 3) if total else 0.0, "比對秒數": round(total),
            **{k: round(v) for k, v in kinds.items()}}


# ---------- 網頁第 3 步：讀取與存檔 ----------

import threading

_lock = threading.Lock()
MAX_COUNT_S = 300.0   # 單次累加的校對時間上限（一段比一句長，放寬到 5 分鐘）


def _audio_url(start: float, end: float) -> str:
    from urllib.parse import urlencode

    return "/api/audio?" + urlencode({"start": f"{max(0, start - 0.15):.2f}", "end": f"{end + 0.15:.2f}"})


def turns_progress(data: dict) -> dict:
    """學員段落確認進度與推算（純函式）。"""
    stu = [t for t in data["段落"] if t["說話者"] != "老師"]
    done = [t for t in stu if t["已確認"]]
    spent = sum(t["校對秒數"] or 0.0 for t in done)
    audio = sum(t["end"] - t["start"] for t in done)
    total = sum(t["end"] - t["start"] for t in stu)
    ratio = spent / audio if audio else None
    return {
        "已確認": len(done), "學員段落數": len(stu), "已花秒數": round(spent),
        "每分鐘聲音要花分鐘": round(ratio, 1) if ratio else None,
        "學員聲音分鐘": round(total / 60, 1),
        "推算全部要花小時": round(total * ratio / 3600, 1) if ratio else None,
    }


def page_data(workdir: str | Path) -> dict:
    from bookclub import names
    from bookclub.config import data_dir

    workdir = Path(workdir)
    repair_turn_ids(workdir)   # 10-03 第八批（#13）：舊檔有重複編號就先修好
    repair_teacher_heads(workdir)   # #300：舊檔學員段落開頭其實是老師的，第一次開頁時修一次
    data = wd.read_json(turns_path(workdir))
    if not data:
        return {"尚未準備": True}
    for t in data["段落"]:
        t["音檔網址"] = _audio_url(t["start"], t["end"])
    for name, p in data["學員"].items():
        sample = next((t for t in data["段落"] if t["說話者"] == name and t["end"] - t["start"] >= 3), None) \
            or next((t for t in data["段落"] if t["說話者"] == name), None)
        p["試聽網址"] = _audio_url(sample["start"], min(sample["end"], sample["start"] + 12)) if sample else None
    roster = names.load_roster(data_dir() / "名冊.csv")
    from bookclub import epcodes as _ep   # 09-29：名冊拿掉代號欄，選單用常用英文名＋這一集用過的

    data["代號選項"] = _ep.code_options(workdir)
    data["代號分組"] = _ep.code_groups(workdir)   # 10-02 第七批：選單分女男、只顯示中文
    # 09-29「學員是誰」改兩欄：左邊選本名（最後一個選項是老師），右邊每個本名在這支影片用哪個英文代號
    data["本名選項"] = sorted({r["canonical"] for r in roster if r.get("canonical")})
    data["名冊代號"] = {r["canonical"]: r["代號"] for r in roster if r.get("canonical") and r["代號"]}
    # #332：舊集數存的本名被補充檔併走（疊加後它不再是本名）時，選項照樣放進去，畫面才對得回「已指定」；存檔內容不改
    used = {p.get("本名") for p in data["學員"].values()} | set((data.get("本名代號") or {}))
    for r in roster:
        old = r.get("原本canonical")
        if old and old in used and old not in data["本名選項"]:
            data["本名選項"] = sorted([*data["本名選項"], old])
            if r["代號"]:
                data["名冊代號"].setdefault(old, r["代號"])
    from bookclub.config import load_settings

    data["老師名稱"] = load_settings().teacher.name
    data.setdefault("本名代號", {})
    from bookclub import personnames   # 09-29：這一集被叫到的名字（第 1 步人名清單），本名選單排最前面

    data["這一集的名字"] = personnames.called_names(workdir)
    from bookclub import epcodes   # 09-29：學員 N 的代號一律照這一集的代號表（右欄＞③＞名冊）

    codes = epcodes.episode_codes(workdir)
    for p in data["學員"].values():
        if p.get("本名") and codes.get(p["本名"]):
            p["代號"] = codes[p["本名"]]
    data["進度"] = turns_progress(data)
    return data


def _recount_people(data: dict) -> None:
    people = data["學員"]
    for p in people.values():
        p["秒數"], p["段數"] = 0.0, 0
    for t in data["段落"]:
        if t["說話者"] != "老師":
            p = people.setdefault(t["說話者"], {"秒數": 0.0, "段數": 0, "點名線索": {}, "代號": None})
            p["秒數"] = round(p["秒數"] + t["end"] - t["start"], 1)
            p["段數"] += 1
    for k in [k for k, p in people.items() if p["段數"] == 0 and not p.get("代號")]:
        del people[k]


def _note_before_teacher(data: dict, t: dict, who: str) -> None:
    """改成老師時記下原本是哪位學員（卡片上的「按錯了，改回○○」用）；改回學員就拿掉。
    那一位沒有別的段落時會從清單拿掉，所以連他的資料（本名等）一起記著，改回同一位時放回去。"""
    if who == "老師":
        if t["說話者"] != "老師":
            t["改老師前"] = t["說話者"]
            t["改老師前資料"] = dict(data["學員"].get(t["說話者"]) or {})
        return
    prev, info = t.pop("改老師前", None), t.pop("改老師前資料", None)
    if who == prev and info and who not in data["學員"]:
        data["學員"][who] = info


def save_turn(workdir: str | Path, tid: str, fields: dict) -> dict:
    """`POST /api/turns/save`：改說話者、校對稿、確認；校對秒數累加。
    帶 `試跑收卡`（#309）：只回改了說話者會收掉哪幾張做過決定的名字卡，不存。"""
    workdir = Path(workdir)
    with _lock:
        data = wd.read_json(turns_path(workdir))
        t = next((x for x in data["段落"] if x["id"] == tid), None)
        if t is None:
            raise KeyError(f"找不到這一段：{tid}")
        if fields.get("試跑收卡"):
            from bookclub import names

            who = str(fields.get("說話者") or t["說話者"])
            after = [{**x, "說話者": who} if x is t else x for x in data["段落"]]
            return {"ok": True, "收掉": names.collect_preview(workdir, after)}
        was_student = t["說話者"] != "老師"
        if "說話者" in fields:
            who = str(fields["說話者"])
            if who == "新學員":
                who = _new_student_name(data)
            _note_before_teacher(data, t, who)
            t["說話者"] = who
            t["說話者是人改的"] = True
            _recount_people(data)
        if "校對稿" in fields:
            t["校對稿"] = str(fields["校對稿"]).strip()
        if "已確認" in fields:
            t["已確認"] = bool(fields["已確認"])
            if t["已確認"]:
                t.pop("代號改過", None)   # 09-30：人重新看過、按了通過，就不再提醒
        if "問老師" in fields:          # 聽不清楚，問老師（覆核工作台）
            t["問老師"] = bool(fields["問老師"])
        if "問老師備註" in fields:
            t["問老師備註"] = str(fields["問老師備註"])
        if "短句保留" in fields:        # 09-29：不重要的短句預設建議刪除；人選「學員整句生成」＝留下
            t["短句保留"] = bool(fields["短句保留"])
        if fields.get("加秒數"):
            t["校對秒數"] = round((t["校對秒數"] or 0.0) + min(float(fields["加秒數"]), MAX_COUNT_S), 1)
        loose = fields.get("說話者") == "老師" and _no_sentences(t)
        if loose:   # 沒有逐字稿句子的段落（手動標的、切在一句話裡面剩下的半句）改成老師：見下面
            data["段落"] = [x for x in data["段落"] if x is not t]
            _recount_people(data)
        wd.write_json(turns_path(workdir), data)
    added, teacher_item = 0, None
    if loose:
        teacher_item = _to_teacher_items(workdir, [t])[0]
    elif fields.get("說話者") == "老師":
        # 那段其實是老師在講話：補找這段裡老師提到的名字（第 1 步只掃判成老師的句子，會漏掉）
        from bookclub import names

        try:
            added = names.append_candidates(workdir, t.get("句子", []),
                                            flipped=t.get("句子", []) if was_student else ())
        except Exception as exc:   # 補找失敗不要擋住改說話者
            print(f"⚠️ 改成老師後補找名字失敗：{exc}")
    return {"ok": True, "段落": t, "進度": turns_progress(data), "補找到的老師名字": added, "改成老師重念": teacher_item}


def _no_sentences(t: dict) -> bool:
    return not t.get("句子")


def _to_teacher_items(workdir: Path, loose: list[dict]) -> list[str]:
    """沒有逐字稿句子的段落改成老師（09-30 宇軒）：這種段落沒辦法自動找名字，放著就是老師原聲、名字照念，
    而且老師的段落不列在第 3 步清單上，人看不到。所以改成一筆「老師這一段用 AI 聲音重念」的項目，
    列在清單上給人確認要念的字（不用重念的按「不用改」）。呼叫前段落要先從段落檔拿掉。"""
    from bookclub import review

    return [review.add_teacher_item(workdir, t["start"], t["end"], text=(t.get("校對稿") or t.get("原文") or ""))
            for t in loose]


def merge_turn(workdir: str | Path, tid: str) -> dict:
    """`POST /api/turns/merge`：這一段併進上一段（說話者用上一段的）。"""
    workdir = Path(workdir)
    with _lock:
        data = wd.read_json(turns_path(workdir))
        ts = data["段落"]
        i = next(k for k, x in enumerate(ts) if x["id"] == tid)
        if i == 0:
            raise ValueError("第一段沒有上一段可以合併")
        a, b = ts[i - 1], ts[i]
        if a["說話者"] == "老師" and b["說話者"] != "老師":   # #312：併進去那些話會照老師原聲留著
            raise ValueError("上一段是老師，不能併進去：併了之後這一段會照原聲留在成品。")
        if a.get("句尾切點") and not b["句子"] and b.get("手動標記"):
            a.pop("句尾切點")     # 切在一句話裡面、剩下的那半句併回來：那一句又整句是這一段的
        elif b.get("句尾切點"):
            a["句尾切點"] = {**(a.get("句尾切點") or {}), **b["句尾切點"]}
        a["end"] = b["end"]
        a["句子"] += b["句子"]
        a["原文"] += b["原文"]
        a["校對稿"] += b["校對稿"]
        a["已確認"] = False
        olds = {x for t in (a, b) for x in (t.get("代號改過") or "").split("、") if x}
        if olds:   # #326：併段不能把「要再看」弄丟
            a["代號改過"] = "、".join(sorted(olds))
        del ts[i]
        _recount_people(data)
        wd.write_json(turns_path(workdir), data)
        return {"ok": True}


def turn_sentences(t: dict, by_id: dict[str, dict]) -> list[dict]:
    """這一段的句子（複製一份），時間與文字照這一段實際的範圍（純函式，09-30）：

    - 人改過段落起訖（提早結束、晚一點開始）時，頭尾的句子會比段落長 → 起訖夾在段落的起訖裡面
      （不然學員重念的時間格會蓋到段落外面別人講的話）
    - 切在句子裡面時（`句尾切點`：{句子 id: 只到第幾個字}），那一句只有前面幾個字是這一段的"""
    out = []
    cut_at = t.get("句尾切點") or {}
    for i in t.get("句子", []):
        if i not in by_id:
            continue
        s = dict(by_id[i])
        if i in cut_at:
            s["text"] = s["text"][:cut_at[i]]
        s["start"], s["end"] = max(s["start"], t["start"]), min(s["end"], t["end"])
        if s["end"] - s["start"] > 0.01:
            out.append(s)
    return out


def map_pos(a: str, b: str, at: int) -> int:
    """b 的第 at 個字的位置，對到 a 的第幾個字（純函式）。校對稿改過字、名字換成代號後長度跟原文不同，
    游標位置要這樣換算；落在改過的那一小塊裡就照比例。"""
    import difflib

    if a == b:
        return max(0, min(at, len(a)))
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if j1 <= at <= j2:
            if tag == "equal":
                return i1 + (at - j1)
            if at == j1:
                return i1
            if at == j2:
                return i2
            return i1 + round((at - j1) * (i2 - i1) / max(1, j2 - j1))
    return len(a)


_NOT_SPOKEN = set(" 　，。、；：？！,.;:?!「」『』（）()…—－-﹐﹑﹖﹗\n")


def _spoken(text: str) -> int:
    return sum(1 for ch in text if ch not in _NOT_SPOKEN)


def cut_time_in_sentence(s: dict, off: int, words: list[dict]) -> tuple[float, bool]:
    """句子 s 的第 off 個字後面是幾秒（純函式）。用逐字稿每個字的時間找；沒有逐字時間就照字數比例估。
    回傳（時間，是不是用逐字時間對到的）。"""
    n, total = _spoken(s["text"][:off]), max(1, _spoken(s["text"]))
    ws = [w for w in words if s["start"] - 0.05 <= (w["start"] + w["end"]) / 2 <= s["end"] + 0.05]
    wtotal = sum(_spoken(w.get("word", "")) for w in ws)
    if ws and wtotal:
        want = n * wtotal / total      # 逐字稿的字數跟句子文字可能差一點，照比例換算
        acc = 0
        for k, w in enumerate(ws):
            acc += _spoken(w.get("word", ""))
            if acc >= want - 0.5:
                nxt = ws[k + 1]["start"] if k + 1 < len(ws) else w["end"]
                return round(min(max((w["end"] + nxt) / 2, s["start"]), s["end"]), 3), True
    return round(s["start"] + (s["end"] - s["start"]) * n / total, 3), False


def split_turn(workdir: str | Path, tid: str, at_char: int) -> dict:
    """`POST /api/turns/split`：在校對稿第 at_char 個字切開（後段先沿用原本的說話者，換人在卡片或 ② 改）。

    - 游標剛好在兩句之間：照句子邊界切成兩段
    - 游標在一句話裡面（09-30 宇軒：學員的最後一句跟老師的話被轉成同一句）：用逐字稿每個字的時間找出切點，
      前段到切點為止（那一句只留前面的字，記在 `句尾切點`）；那一句剩下的字自己成一段「手動標記」的段落
      （沒有句子，照起訖與校對稿處理）；後面還有句子的話再成一段
    游標位置是校對稿的位置，先換算回原文（校對稿改過字、換過代號，字數不一樣）。
    切之前的整段另外記下來，卡片上可以「併回切開前」（`unsplit.py`，#309）。"""
    from bookclub import unsplit

    workdir = Path(workdir)
    earlier = unsplit.prune(workdir)   # 切之前還放得回去的紀錄（再切一次要接上去）
    with _lock:
        data = wd.read_json(turns_path(workdir))
        speakers = wd.read_json(wd.speakers_path(workdir))
        sent = {s["id"]: s for s in speakers["sentences"]}
        ts = data["段落"]
        i = next(k for k, x in enumerate(ts) if x["id"] == tid)
        t = ts[i]
        orig = copy.deepcopy(t)
        person = copy.deepcopy(data["學員"].get(t["說話者"]))
        ss = turn_sentences(t, sent)
        raw = "".join(x["text"] for x in ss)
        edited = t.get("校對稿") or ""
        at_char = max(0, min(int(at_char), len(edited)))
        pos = map_pos(raw, edited, at_char) if raw else 0
        if not ss or pos <= 0 or pos >= len(raw) or not edited[:at_char].strip() or not edited[at_char:].strip():
            raise ValueError("游標要放在這一段文字的中間（前後都要有字）才能切開")
        acc, k, off = 0, 0, 0
        for k, x in enumerate(ss):
            if pos <= acc + len(x["text"]):
                off = pos - acc
                break
            acc += len(x["text"])
        ids = [x["id"] for x in ss]
        old_end, old_cuts = t["end"], dict(t.get("句尾切點") or {})
        base = {**t, "已確認": False, "校對秒數": None, "說話者是人改的": True}
        base.pop("句尾切點", None)
        made = []
        if off == len(ss[k]["text"]):          # 剛好在兩句之間
            first, rest = ids[:k + 1], ids[k + 1:]
            t.update({"句子": first, "end": ss[k]["end"], "原文": raw[:pos], "校對稿": edited[:at_char].strip(), "已確認": False})
            t["句尾切點"] = {x: n for x, n in old_cuts.items() if x in first}
            new = {**base, "id": _unique_id(data, t["id"]), "句子": rest, "start": ss[k + 1]["start"], "end": old_end,
                   "原文": raw[pos:], "校對稿": edited[at_char:].strip() or raw[pos:], "換人依據": "人工切開",
                   "句尾切點": {x: n for x, n in old_cuts.items() if x in rest}}
            made.append(new)
            where = "句子之間"
        else:                                   # 在一句話裡面
            merged = wd.read_json(wd.merged_transcript_path(workdir), default={}) or {}
            cut, exact = cut_time_in_sentence(ss[k], off, merged.get("words") or [])
            cut = min(max(cut, ss[k]["start"] + 0.05), ss[k]["end"] - 0.05)
            sent_end_raw = acc + len(ss[k]["text"])          # 這一句在原文的結尾位置
            e_end = map_pos(edited, raw, sent_end_raw)       # 對回校對稿
            e_end = max(at_char, min(e_end, len(edited)))
            first, rest = ids[:k + 1], ids[k + 1:]
            t.update({"句子": first, "end": cut, "原文": raw[:pos], "校對稿": edited[:at_char].strip(), "已確認": False})
            t["句尾切點"] = {**{x: n for x, n in old_cuts.items() if x in first}, ids[k]: off}
            tail_raw = raw[pos:sent_end_raw]
            tail = {**base, "id": _unique_id(data, t["id"]), "句子": [], "start": cut, "end": ss[k]["end"],
                    "原文": tail_raw, "校對稿": edited[at_char:e_end].strip() or tail_raw, "手動標記": True,
                    "換人依據": "人工切開（切在一句話裡面）", "切點是估的": not exact}
            made.append(tail)
            if rest:
                data["段落"] = ts      # _unique_id 要看得到剛做的那一段
                ts.insert(i + 1, tail)
                new = {**base, "id": _unique_id(data, t["id"]), "句子": rest, "start": ss[k + 1]["start"], "end": old_end,
                       "原文": raw[sent_end_raw:], "校對稿": edited[e_end:].strip() or raw[sent_end_raw:],
                       "換人依據": "人工切開", "句尾切點": {x: n for x, n in old_cuts.items() if x in rest}}
                ts.remove(tail)
                made.append(new)
            where = "一句話裡面" + ("" if exact else "（沒有逐字時間，切點是照字數估的，請聽一下再改時間）")
        for t2 in (t, *made):
            if not t2.get("句尾切點"):
                t2.pop("句尾切點", None)
        for n, m in enumerate(made, start=1):
            ts.insert(i + n, m)
        _recount_people(data)
        wd.write_json(turns_path(workdir), data)
        result = {"ok": True, "切在": where, "新段落": [m["id"] for m in made], "切點": t["end"]}
    try:
        unsplit.note(workdir, earlier, orig, person, result["新段落"])
    except Exception as exc:  # noqa: BLE001 — 紀錄寫不出來不擋切開
        print(f"⚠️ 併回切開前的紀錄沒寫成：{type(exc).__name__}")
    return result


def set_person_code(workdir: str | Path, person: str, code: str | None) -> dict:
    """`POST /api/turns/person`：學員 N 換成哪個英文名（名冊代號）。"""
    workdir = Path(workdir)
    with _lock:
        data = wd.read_json(turns_path(workdir))
        data["學員"].setdefault(person, {"秒數": 0.0, "段數": 0, "點名線索": {}})["代號"] = code or None
        wd.write_json(turns_path(workdir), data)
        return {"ok": True}


UNKNOWN_REAL = "__unknown"   # 「學員是誰」左欄：不知道是誰（照樣換聲音）


def set_real_name(workdir: str | Path, person: str, real: str | None) -> dict:
    """`POST /api/turns/realname`：學員 N 的本名（09-29 宇軒：「學員是誰」左欄）。
    選老師（`settings.toml` 的 `[teacher] name`，預設「老師」）＝這一位的段落全部改成老師，並補找老師提到的名字。
    其他本名：記下本名，英文代號用這支影片右欄設過的；沒設過就用名冊上的代號。
    自動配代號因性別等原因留白時，回應多 `留白原因`（#326）。"""
    from bookclub import names
    from bookclub.config import data_dir, load_settings

    workdir = Path(workdir)
    teacher = load_settings().teacher.name
    if real == UNKNOWN_REAL:   # 09-29 宇軒：聽得出不是其他人、但不知道本名：照樣換聲音，不用本名
        with _lock:
            data = wd.read_json(turns_path(workdir))
            p = data["學員"].setdefault(person, {"秒數": 0.0, "段數": 0, "點名線索": {}})
            old = p.get("本名")
            p["本名"], p["本名未知"], p["代號"] = None, True, None   # 自動配的代號是名冊上別人的，清掉
            wd.write_json(turns_path(workdir), data)
        if old:
            from bookclub import epcodes

            epcodes.release_auto(workdir, old)   # 10-07：原本那個本名自動配、人沒改過的代號收回來
        return {"ok": True, "學員": person, "本名": None, "本名未知": True, "代號": None}
    if real and real in (teacher, "老師"):
        ids = [t["id"] for t in wd.read_json(turns_path(workdir))["段落"] if t["說話者"] == person]
        if not ids:
            raise KeyError(f"{person} 沒有段落")
        return {**reassign_turns(workdir, ids, "老師"), "改成老師": True}
    roster = {r["canonical"]: r["代號"] for r in names.load_roster(data_dir() / "名冊.csv") if r.get("canonical")}
    # 人名清單裡的寫法對到名冊本名（例如選了逐字稿裡的暱稱）
    from bookclub import personnames

    for p0 in (wd.read_json(personnames.people_path(workdir), default=None) or {}).get("人名", []):
        if real and p0.get("名冊本名") and real in (p0["名字"], *p0["其他寫法"]):
            real = p0["名冊本名"]
    from bookclub import epcodes

    with _lock:
        data = wd.read_json(turns_path(workdir))
        p = data["學員"].setdefault(person, {"秒數": 0.0, "段數": 0, "點名線索": {}})
        old = p.get("本名")
        p["本名"] = real or None
        p.pop("本名未知", None)
        if real:
            p["代號"] = epcodes.episode_codes(workdir).get(real) or roster.get(real) or p.get("代號")
        wd.write_json(turns_path(workdir), data)
    # 10-07 宇軒：選了學員 N 是誰之後當場自動配代號（依性別、不撞名，算決定好、標「自動配」，人可以改）
    if old and old != real:
        epcodes.release_auto(workdir, old)   # 原本那個本名自動配、人沒改過的代號收回來
    why = epcodes.auto_for_student_why(workdir, real) if real else {}
    code = epcodes.episode_codes(workdir).get(real) if real else None
    # 1024-2 #276：選了本名（換了人）就背景補找老師點名這個名字的地方。名冊上沒有的（人名清單抓到的）名冊照舊不動
    # （10-07），補找時由 `personnames.episode_names` 帶進比對；名冊上有、但第 1 步之後才加進名冊的（審查必修 2）
    # 第 1 步也沒掃過。不然老師叫他名字的那幾句不會有卡、成品裡照原聲。已經有的候選不會重複加
    rescan = bool(real) and real != old
    if rescan:
        personnames.request_rescan(workdir)
    res = {"ok": True, "學員": person, "本名": real or None, "代號": code or p.get("代號"), "自動配代號": why.get("代號"),
           "補找中": rescan}
    if why.get("留白原因"):   # 12-04 #326：沒配到代號要讓畫面說得出原因
        res["留白原因"] = why["留白原因"]
    return res


def set_name_code(workdir: str | Path, real: str, code: str | None, *, add_roster: bool = True) -> dict:
    """`POST /api/turns/namecode`：這個本名在這支影片用哪個代號（右欄）；同一個本名的學員 N 一起改。
    本名不在名冊上（第 1 步人名清單抓到的）：名字加進名冊（代號不寫進名冊），並補找老師提到這個名字的地方（人手動選代號時）。
    10-07 宇軒：自動配（`add_roster=False`）只記這一集，不動名冊、不重掃名字候選。"""
    from bookclub import epcodes as _ep

    with _ep._auto_lock:   # 10-07 審查：跟自動配同一把鎖，挑代號到寫入之間不會被插隊
        return _set_name_code(Path(workdir), real, code, add_roster)


def _set_name_code(workdir: Path, real: str, code: str | None, add_roster: bool = True) -> dict:
    from bookclub import names, personnames
    from bookclub import epcodes as _ep
    from bookclub.config import data_dir

    _ep.clear_auto(workdir, real)   # 10-07：人自己選了代號（自動配的會在這之後再標回去）
    rescan = False
    if add_roster and code and not any(r["canonical"] == real for r in names.load_roster(data_dir() / "名冊.csv")):
        alts = next((p["其他寫法"] for p in (wd.read_json(personnames.people_path(workdir), default=None) or {}).get("人名", [])
                     if p["名字"] == real), [])
        personnames.add_to_roster(real, alts)   # 10-07：名字加進名冊，代號只記這一集
    if add_roster and code:   # 1024-2 審查必修 2：名冊上本來就有、但第 1 步之後才加的，也要補找（已有的候選不重複加）
        rescan = True
    with _lock:
        data = wd.read_json(turns_path(workdir))
        data.setdefault("本名代號", {})[real] = code or None
        n = 0
        for p in data["學員"].values():
            if p.get("本名") == real:
                p["代號"] = code or None
                n += 1
        wd.write_json(turns_path(workdir), data)
    from bookclub import epcodes

    epcodes.sync(workdir)   # 老師講到這個名字、保留原聲學員講到的，一起換成這個代號
    if rescan:   # 10-16 審查（#234）：補找老師提到這個名字的地方改到背景做（跟 ③ 同一套），不用等幾十秒
        personnames.request_rescan(workdir)
    return {"ok": True, "本名": real, "代號": code, "改了幾位": n, "補找到的老師名字": 0, "補找中": rescan}


# ---------- 09-26：開始前確認「學員是誰」、漏抓的學員發言 ----------

def _new_student_name(data: dict) -> str:
    used = set(data["學員"]) | {t["說話者"] for t in data["段落"]} | {t.get("改老師前") or "" for t in data["段落"]}   # 「改回○○」指著的編號不重用
    n = 1 + max([int(k[2:]) for k in used if k.startswith("學員") and k[2:].isdigit()] or [0])
    return f"學員{n}"


def _unique_id(data: dict, base: str, taken: set[str] | None = None) -> str:
    ids = {t["id"] for t in data["段落"]} | (taken or set())
    k = 1
    while f"{base}m{k}" in ids:
        k += 1
    return f"{base}m{k}"


_U_ID = re.compile(r"^U(\d+)")


def _next_u_id(data: dict) -> str:
    """10-03 第八批（#13）：手動標的短段落（沒有句子）編號＝目前 U 開頭最大的號碼＋1（也看用過的最大號，
    刪掉的號碼不再用，免得生成紀錄裡舊的那段對到新的段落）。"""
    nums = [int(m.group(1)) for t in data["段落"] if (m := _U_ID.match(str(t.get("id", ""))))]
    n = 1 + max(nums + [int(data.get("U最大號") or 0)] or [0])
    data["U最大號"] = n
    return f"U{n:03d}"


def fix_duplicate_ids(data: dict, records: list[dict] | None = None) -> list[tuple[str, str]]:
    """10-03 第八批（#13）：`段落` 裡編號重複的，後面那一段換新編號（就地改 data），回傳 [(舊, 新), ...]。

    生成紀錄（`生成/學員紀錄.json` 的 `句子[]`，每筆有 `段落` 與 `slot`）已經用這個編號的那一段保留原編號：
    同編號的幾段裡，時間跟生成紀錄重疊的那一段留原編號，其他換；都沒有生成紀錄就第一段留。"""
    groups: dict[str, list[dict]] = {}
    for t in data["段落"]:
        groups.setdefault(t["id"], []).append(t)
    taken = set(groups)
    changed: list[tuple[str, str]] = []
    for tid, ts in groups.items():
        if len(ts) < 2:
            continue
        slots = [r.get("slot") for r in (records or []) if r.get("段落") == tid and r.get("slot")]

        def used(t: dict) -> bool:
            return any(a < t["end"] and t["start"] < b for a, b in slots)

        keep = next((t for t in ts if used(t)), ts[0])
        for t in ts:
            if t is keep:
                continue
            if _U_ID.match(tid):
                new = _next_u_id(data)
                while new in taken:
                    new = _next_u_id(data)
            else:
                new = _unique_id(data, tid.split("m")[0], taken)
            t["id"] = new
            taken.add(new)
            changed.append((tid, new))
    return changed


def repair_turn_ids(workdir: str | Path, log=print) -> list[tuple[str, str]]:
    """讀 `校對/段落.json` 時檢查編號重複；有就修好寫回（第 3 步開頁時呼叫）。"""
    from bookclub import students

    workdir = Path(workdir)
    with _lock:
        data = wd.read_json(turns_path(workdir))
        if not data or not data.get("段落"):
            return []
        ids = [t["id"] for t in data["段落"]]
        if len(ids) == len(set(ids)):
            return []
        records = (wd.read_json(students.log_path(workdir), default=None) or {}).get("句子", [])
        changed = fix_duplicate_ids(data, records)
        wd.write_json(turns_path(workdir), data)
    if changed:
        log(f"⚠️ [段落] 校對/段落.json 有重複的段落編號，已改：{'、'.join(f'{a}→{b}' for a, b in changed)}")
    return changed


def merge_person(workdir: str | Path, src: str, dst: str) -> dict:
    """`POST /api/turns/merge_person`：兩位其實是同一人（例如學員 3 和 7），src 的段落全部改成 dst。"""
    if src == dst:
        raise ValueError("要合併的兩位是同一位")
    workdir = Path(workdir)
    with _lock:
        data = wd.read_json(turns_path(workdir))
        if dst not in data["學員"]:
            raise KeyError(f"找不到 {dst}")
        n = 0
        for t in data["段落"]:
            if t.get("改老師前") == src:   # 併掉的那一位：「按錯了，改回○○」跟著改指到併入的那位
                t["改老師前"] = dst
            if t["說話者"] == src:
                t["說話者"], t["說話者是人改的"] = dst, True
                n += 1
        old = data["學員"].pop(src, None) or {}
        if not data["學員"][dst].get("代號") and old.get("代號"):
            data["學員"][dst]["代號"] = old["代號"]
        _recount_people(data)
        wd.write_json(turns_path(workdir), data)
        return {"ok": True, "改了幾段": n}


def reassign_turns(workdir: str | Path, ids: list[str], who: str) -> dict:
    """`POST /api/turns/reassign`：幾段一起改說話者（把一位拆成兩位：選幾段改成「新學員」；
    09-29 加：聲音辨識把老師判成學員時，選幾段改成「老師」，並補找這幾段裡老師提到的名字）。"""
    workdir = Path(workdir)
    with _lock:
        data = wd.read_json(turns_path(workdir))
        if who == "新學員":
            who = _new_student_name(data)
            data["學員"][who] = {"秒數": 0.0, "段數": 0, "點名線索": {}, "代號": None}
        want = set(ids)
        hit = [t for t in data["段落"] if t["id"] in want]
        if not hit:
            raise KeyError("找不到要改的段落")
        flipped = [sid for t in hit if t["說話者"] != "老師" for sid in t.get("句子", [])]
        for t in hit:
            _note_before_teacher(data, t, who)
            t["說話者"], t["說話者是人改的"] = who, True
        loose = [t for t in hit if who == "老師" and _no_sentences(t)]
        if loose:
            data["段落"] = [x for x in data["段落"] if not any(x is t for t in loose)]
        _recount_people(data)
        wd.write_json(turns_path(workdir), data)
    added, teacher_items = 0, []
    if who == "老師":
        from bookclub import names

        teacher_items = _to_teacher_items(workdir, loose)
        try:
            added = names.append_candidates(workdir, [sid for t in hit for sid in t.get("句子", [])], flipped=flipped)
        except Exception as exc:   # 補找失敗不要擋住改說話者
            print(f"⚠️ 改成老師後補找名字失敗：{exc}")
    return {"ok": True, "說話者": who, "改了幾段": len(hit), "補找到的老師名字": added, "改成老師重念": teacher_items}


def mark_student(workdir: str | Path, start: float, end: float, who: str, dry_run: bool = False) -> dict:
    """`POST /api/turns/mark_student`：用 I／O 標一段改成學員段落（段落分析漏抓、判成老師的學員發言）。

    句子中點落在起訖裡的句子切出來成學員段落，原本的段落在句子邊界切開；一句都沒有（例如只有 2 秒、
    被併進老師的長句）就照標的起訖建一段「手動標記」的段落，逐字稿先放蓋到的句子當初稿。"""
    if end <= start:
        raise ValueError("結束時間要晚於開始時間")
    workdir = Path(workdir)
    with _lock:
        data = wd.read_json(turns_path(workdir))
        speakers = wd.read_json(wd.speakers_path(workdir)) or {}
        sent = {s["id"]: s for s in speakers.get("sentences", [])}
        if who == "新學員":
            who = _new_student_name(data)
        data["學員"].setdefault(who, {"秒數": 0.0, "段數": 0, "點名線索": {}, "代號": None})
        inside = {sid for sid, s in sent.items() if start <= (s["start"] + s["end"]) / 2 <= end}
        mark = {"說話者": who, "文字判斷": "學員", "說話者是人改的": True, "換人依據": "人工標記（I／O）",
                "內容類型": "學員分享", "已確認": False, "校對秒數": None}
        out, made = [], []
        for t in data["段落"]:
            ids = t["句子"]
            if not any(i in inside for i in ids):
                out.append(t)
                continue
            runs: list[tuple[bool, list[str]]] = []
            for i in ids:
                if runs and runs[-1][0] == (i in inside):
                    runs[-1][1].append(i)
                else:
                    runs.append((i in inside, [i]))
            for k, (isin, run) in enumerate(runs):
                part = {**t, "句子": run, "start": sent[run[0]]["start"], "end": sent[run[-1]]["end"],
                        "原文": "".join(sent[s]["text"] for s in run)}
                part["校對稿"] = t["校對稿"] if len(runs) == 1 else part["原文"]
                if k:   # 10-03 第八批（#13）：新編號跟整份段落比（含還沒排到的），不只跟已經排好的比
                    part["id"] = _unique_id({"段落": data["段落"] + out}, t["id"])
                if isin:
                    part.update(mark)
                    made.append(part)
                out.append(part)
        if not made:
            near = [s for s in sorted(sent.values(), key=lambda s: s["start"]) if s["start"] < end and start < s["end"]]
            text = "".join(s["text"] for s in near)
            part = {"id": _next_u_id(data), "start": round(start, 3), "end": round(end, 3), "句子": [], "原文": text,
                    "校對稿": text, "聲音判斷": "不確定", "信心": None, "老師點名": None, "文字學員編號": None,
                    "手動標記": True, **mark}
            out.append(part)
            made.append(part)
        # 同一次標出來、前後相連的學員段落併成一段
        made_ids = {id(t) for t in made}
        merged: list[dict] = []
        for t in sorted(out, key=lambda x: x["start"]):
            if merged and id(t) in made_ids and id(merged[-1]) in made_ids:
                a = merged[-1]
                a.update({"end": t["end"], "句子": a["句子"] + t["句子"], "原文": a["原文"] + t["原文"],
                          "校對稿": a["校對稿"] + t["校對稿"]})
                continue
            merged.append(t)
        data["段落"] = merged
        if dry_run:
            from bookclub import names

            return {"ok": True, "收掉": names.collect_preview(workdir, merged)}
        _recount_people(data)
        wd.write_json(turns_path(workdir), data)
        return {"ok": True, "說話者": who, "段落": [t["id"] for t in merged if id(t) in made_ids]}
