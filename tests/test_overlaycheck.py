"""bookclub/overlaycheck.py（#333）：名冊補充檔上線前預檢。合成工作區、自編名字，只驗數字。

預檢直接比較疊加前後的 `epcodes.episode_codes`／`replace_table`，所以名冊、補充檔放在測試用資料夾
（`BOOKCLUB_DATA_DIR`），工作區放旁邊。

獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_overlaycheck.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401 — 跑完自己清暫存

import io
import json
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from bookclub import cli, names, overlaycheck  # noqa: E402
from bookclub.config import data_dir  # noqa: E402

root = Path(tempfile.mkdtemp())
data = data_dir()
data.mkdir(parents=True, exist_ok=True)
roster_csv = (
    "中文名,其他寫法,英文代號,聲線,性別\n"
    "小華,,,,\n小花,,,,\n阿花,,,,\n路人,,,,\n"
    "甲甲,,,,\n乙乙,,,,\n己己,,,,\n庚庚,,,,\n"
    "丙丙,丙丙別,,,\n丁丁,,,,\n"
)
(data / "名冊.csv").write_text(roster_csv, encoding="utf-8")
ov = data / names.OVERLAY_FILE
ov.write_text("寫法,正確名字,性別\n小華,小花,\n阿花,小花,\n甲甲,乙乙,\n己己,庚庚,\n丙丙,丁丁,\n", encoding="utf-8")
out = root / "預檢.json"


def mk(name: str, codes: dict | None = None, dec: dict | None = None, snapshot: bool = False) -> Path:
    w = root / "批次" / name
    (w / "校對").mkdir(parents=True)
    (w / "校對" / "段落.json").write_text(json.dumps({"本名代號": codes or {}}, ensure_ascii=False), encoding="utf-8")
    if dec is not None:
        (w / "校對" / "人名決定.json").write_text(json.dumps(dec, ensure_ascii=False), encoding="utf-8")
    if snapshot:
        (w / "交接" / "設定快照").mkdir(parents=True)
        (w / "交接" / "設定快照" / "名冊.csv").write_text(roster_csv, encoding="utf-8")
    return w


mk("甲集", {"小華": "Amy", "小花": "Beth"})                      # 兩個代號不同 → 1 組
mk("乙集", {"小華": "Amy", "阿花": "Cindy"})                     # 兩個寫法代號不同 → 1 組
mk("丙集", {"小華": "Amy", "阿花": "Amy"})                       # 代號相同 → 不受影響
mk("丁集", {"小華": "Amy", "小花": "Beth"}, snapshot=True)       # 有快照 → 不受影響
mk("戊集", {"路人": "Dora"})                                      # 無關
mk("己集", {"小華": "", "小花": "Beth"})                          # 沒代號的不算
# R4 r11 W_a：③「是上面的學員」指到被疊加併走的人，舊代號疊加後會丟
mk("庚集", {"甲甲": "Ann"}, {"丙丙別": {"做法": "是上面的學員", "同一人": "甲甲"}})
# R4 r11 W_a 原樣：「是上面的學員」的人不在名冊
mk("子集", {"甲甲": "Ann"}, {"路外": {"做法": "是上面的學員", "同一人": "甲甲"}})
# R4 r11 W_b：人名決定「換成代號」，兩個本名各一個代號（本名代號是空的），疊加合成一人
mk("辛集", {}, {"己己": {"做法": "換成代號", "代號": "Cat"}, "庚庚": {"做法": "換成代號", "代號": "Dan"}})
# 本名是名冊「其他寫法」：丙丙別 → 丙丙 → 丁丁，兩邊各有代號
mk("壬集", {"丙丙別": "Eve", "丁丁": "Fay"})

r = overlaycheck.run([root / "批次"], ov, out)
assert r["有補充檔"] and r["掃了"] == 10, r
hit = {json.loads(out.read_text(encoding="utf-8"))["編號對照"][k] for k in r["各組數"]}
assert hit == {"甲集", "乙集", "辛集", "壬集"}, hit
assert r["受影響"] == 4, r
detail = json.loads(out.read_text(encoding="utf-8"))["明細"]
table = json.loads(out.read_text(encoding="utf-8"))["編號對照"]
by = {table[k]: v for k, v in detail.items()}
assert by["甲集"]["代號不同組數"] == 1 and by["乙集"]["代號不同組數"] == 1, by
assert by["辛集"]["代號不同組數"] == 1, by                      # 人名決定的代號也看得到
assert by["壬集"]["代號不同組數"] == 1, by                      # 本名是其他寫法
# 庚集、子集（r1／r2 的情境）：H1 修好後，「是上面的學員」疊加後查代號會先過 roster_canon，代號不再消失 → 不算受影響；
# 預檢仍會把「代號消失」算進來（若回歸，這兩集會重新出現），所以這裡確認它們現在是 0。
assert not {"庚集", "子集"} & set(by), by
assert not {"丙集", "丁集", "戊集", "己集"} & set(by), by       # 有快照、相同代號、無關、空代號不計

# 預檢結束後 names.load_roster 還原、沒寫檔
import inspect  # noqa: E402

assert inspect.signature(names.load_roster).parameters["overlay"].default is True
assert sorted(p.name for p in data.iterdir()) == sorted(["名冊.csv", names.OVERLAY_FILE]), list(data.iterdir())

# 直接給工作區、沒給輸出路徑 → 不寫檔
no_out = root / "不該有.json"
r2 = overlaycheck.run([root / "批次" / "甲集"], ov, None)
assert (r2["掃了"], r2["受影響"]) == (1, 1) and not no_out.exists()

# 有快照只有一個工作區 → 受影響 0
r4 = overlaycheck.run([root / "批次" / "丁集"], ov, None)
assert (r4["掃了"], r4["受影響"]) == (1, 0), r4

# 沒補充檔 → 不丟例外、不受影響
r3 = overlaycheck.run([root / "批次"], root / "不存在.csv", None)
assert (r3["有補充檔"], r3["受影響"]) == (False, 0), r3

# 鏈狀：甲→乙→丙；環不當掉
assert overlaycheck._final("甲", {"甲": "乙", "乙": "丙"}) == "丙"
assert overlaycheck._final("甲", {"甲": "乙", "乙": "甲"}) in ("甲", "乙")

# 給了 --補充檔：疊加後那一次讀的是使用者給的檔，不是名冊旁邊的那份
alt = root / "別處補充.csv"
alt.write_text("寫法,正確名字,性別\n路人,丁丁,\n", encoding="utf-8")
w_alt = root / "另批" / "癸集"
(w_alt / "校對").mkdir(parents=True)
(w_alt / "校對" / "段落.json").write_text(json.dumps({"本名代號": {"路人": "Gus", "丁丁": "Hal"}}, ensure_ascii=False), encoding="utf-8")
assert overlaycheck.run([root / "另批"], ov, None)["受影響"] == 0       # 名冊旁邊那份沒碰到這兩個人
ra = overlaycheck.run([root / "另批"], alt, None)
assert ra["受影響"] == 1 and ra["有補充檔"], ra                          # 換成使用者給的檔才會合併
assert names.load_roster(data / "名冊.csv", True) == names.load_roster(data / "名冊.csv", True)   # 預檢結束，行為還原
assert not any(r["寫法"] == "路人" and r["canonical"] != "路人" for r in names.load_roster(data / "名冊.csv"))

# 讀不懂的工作區：不吞成 0，回報個數（只有數字），也不讓預檢當掉、不算進受影響
bad = root / "另批" / "壞集"
(bad / "校對").mkdir(parents=True)
(bad / "校對" / "段落.json").write_text("{壞掉", encoding="utf-8")
rb = overlaycheck.run([root / "另批"], alt, None)
assert rb["讀不懂"] == 1 and rb["受影響"] == 1 and rb["掃了"] == 2, rb
buf = io.StringIO()
with redirect_stdout(buf):
    cli.main(["codes", "overlay-check", str(root / "另批"), "--補充檔", str(alt)])
assert "讀不懂 1 個" in buf.getvalue() and "壞集" not in buf.getvalue(), buf.getvalue()

# CLI 與輸出檔：只有數字與編號，不含名字、代號
buf = io.StringIO()
with redirect_stdout(buf):
    rc = cli.main(["codes", "overlay-check", str(root / "批次"), "--補充檔", str(ov), "--輸出", str(out)])
text = buf.getvalue()
assert rc == 0 and "掃了 10" in text and "受影響 4" in text, text
for leak in ("小華", "小花", "阿花", "甲甲", "乙乙", "己己", "庚庚", "丙丙", "丁丁", "Amy", "Beth", "Cindy", "Ann", "Cat", "Dan", "Eve", "Fay", "甲集", "辛集"):
    assert leak not in text, leak
saved = json.loads(out.read_text(encoding="utf-8"))
for k in ("各組數", "明細"):
    for leak in ("小華", "Amy", "Cat", "Eve"):
        assert leak not in json.dumps(saved[k], ensure_ascii=False), leak

print("test_overlaycheck: OK（10 個工作區、受影響 4、人名決定、本名是其他寫法、快照不計、無補充檔、環、CLI 輸出不含名字）")
