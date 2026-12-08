"""名冊補充檔（#332）上線前的預檢（#333）：舊工作區的代號，疊加後會不會被合併改寫或掉光。

直接拿同一個工作區算兩次 `epcodes.episode_codes`／`replace_table`：一次補充檔不生效（行程內暫時把
`names.load_roster` 預設 overlay 關掉，結束就還原、不寫檔），一次生效，比較：
- (a) 同一個最終的人底下，疊加前有 2 個以上不同代號的組數（疊加後會合成一個）。
- (b) 疊加前有代號、疊加後變空的寫法數（`replace_table` 的列）。
這樣連「人名決定」的「是上面的學員」「換成代號」、本名是名冊「其他寫法」的情況都看得到。
有設定快照（`交接/設定快照/名冊.csv`）的工作區讀的是快照、不吃疊加 → 不受影響。

隱私：回傳與輸出只有數字與短編號（W1、W2…），不放人名、代號、逐字稿。
編號對照（編號 → 資料夾名稱）只在給了輸出路徑時寫進本機檔。
"""

from __future__ import annotations

import functools
import json
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from bookclub import epcodes, handoff, names
from bookclub.config import data_dir
from bookclub.turns import turns_path
from bookclub.workdir import read_json


def find_workdirs(paths: list[str | Path]) -> list[Path]:
    """每個參數：自己就是工作區（有 `校對/段落.json`）就算一個，否則往下找一到兩層。"""
    out: list[Path] = []
    for p in map(Path, paths):
        if turns_path(p).is_file():
            found = [p]
        else:
            found = sorted({f.parent.parent for pat in ("*/校對/段落.json", "*/*/校對/段落.json") for f in p.glob(pat)})
        out += [w for w in found if w not in out]
    return out


def _final(name: str, mapping: dict[str, str]) -> str:
    seen = {name}
    while mapping.get(name) and mapping[name] not in seen:   # 鏈狀解到底；load_overlay 已排掉環，這裡只是防呆
        name = mapping[name]
        seen.add(name)
    return name


@contextmanager
def _overlay_default(on: bool, overlay_file: Path | None = None):
    """行程內暫時改 `names.load_roster` 的 overlay 預設（呼叫端沒明講 overlay 時用這個值），離開就還原。
    給了 `overlay_file`（使用者用 `--補充檔` 指定的檔）時，疊加那一步讀這個檔，而不是名冊旁邊的補充檔。"""
    orig = names.load_roster
    orig_parse = names._parse_overlay

    @functools.wraps(orig)
    def wrapped(path, overlay=on, *a, **k):
        return orig(path, overlay, *a, **k)

    @functools.wraps(orig_parse)
    def parse(path, *a, **k):
        return orig_parse(overlay_file, *a, **k)

    with mock.patch.object(names, "load_roster", wrapped), \
            mock.patch.object(names, "_parse_overlay", parse if overlay_file else orig_parse):
        yield


def _snapshot(workdir: Path, on: bool, overlay_file: Path | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """({本名: 代號}, {寫法: 替換表上的代號})。"""
    with _overlay_default(on, overlay_file if on else None):
        codes = epcodes.episode_codes(workdir)
        table = {r["寫法"]: r.get("代號") or "" for r in epcodes.replace_table(workdir)}
    return codes, table


def check_workdir(workdir: Path, mapping: dict[str, str], overlay_file: Path | None = None) -> tuple[int, int]:
    """(代號不同的組數, 代號消失的寫法數)；有設定快照＝(0, 0)。工作區讀不懂就丟例外，由 `run` 算進「讀不懂」。"""
    if (handoff.snapshot_dir(workdir) / "名冊.csv").is_file():
        return 0, 0
    before_codes, before_tab = _snapshot(workdir, False)
    after_codes, after_tab = _snapshot(workdir, True, overlay_file)
    groups: dict[str, set[str]] = {}
    for real, code in before_codes.items():
        if code:
            groups.setdefault(_final(real, mapping), set()).add(code)
    differ = sum(1 for cs in groups.values() if len(cs) >= 2)
    gone = {w for w, c in before_tab.items() if c and not after_tab.get(w)}
    gone |= {k for k, c in before_codes.items() if c and not (after_codes.get(k) or after_codes.get(_final(k, mapping)))}
    lost = len(gone)   # 替換表上掉的寫法，加上不在名冊的名字（人名決定「是上面的學員」）掉的代號；同名只算一次
    return differ, lost


def run(paths: list[str | Path], overlay_path: str | Path | None = None, out_path: str | Path | None = None) -> dict:
    """回傳 {"有補充檔", "掃了", "讀不懂"（讀不懂的工作區數，不算進受影響）, "受影響", "各組數": {編號: 組數＋消失數}, "明細": {編號: {代號不同組數, 代號消失數}}}（只有數字）；給了 out_path 就寫編號對照。"""
    ov = Path(overlay_path) if overlay_path else data_dir() / names.OVERLAY_FILE
    mapping = names.load_overlay(ov)["對照"] if ov.is_file() else {}
    dirs = find_workdirs(paths)
    hit: dict[str, int] = {}
    detail: dict[str, dict[str, int]] = {}
    table: dict[str, str] = {}
    unreadable = 0
    for i, w in enumerate(dirs, 1):
        try:
            differ, lost = check_workdir(w, mapping, ov if overlay_path else None) if mapping else (0, 0)
        except Exception:   # 讀不懂的工作區只算個數，不讓預檢當掉、也不印內容
            unreadable += 1
            continue
        if differ or lost:
            hit[f"W{i}"] = differ + lost
            detail[f"W{i}"] = {"代號不同組數": differ, "代號消失數": lost}
            table[f"W{i}"] = w.name
    if out_path and table:
        Path(out_path).write_text(json.dumps({"編號對照": table, "各組數": hit, "明細": detail}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"有補充檔": bool(mapping), "掃了": len(dirs), "讀不懂": unreadable, "受影響": len(hit), "各組數": hit, "明細": detail}
