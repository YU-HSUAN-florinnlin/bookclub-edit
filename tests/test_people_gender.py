"""人名清單的「性別」欄（代號依性別配對用）：parse_reply、fill_genders、ai_gender、命令列。Claude 用假的 call。

獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_people_gender.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401 — 暫存資料夾跑完自己清（要在 tempfile 之前）

import json
import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests"))

_DATA = Path(tempfile.mkdtemp())
(_DATA / "名冊.csv").write_text("中文名,其他寫法,英文代號,聲線,性別\n林小美,美美、阿美,,,\n", encoding="utf-8")
os.environ["BOOKCLUB_DATA_DIR"] = str(_DATA)

from bookclub import personnames  # noqa: E402
from bookclub import workdir as wd  # noqa: E402


def _workdir(people: list[dict]) -> Path:
    root = Path(tempfile.mkdtemp())
    sents = [{"id": f"s{i}", "start": float(i), "end": i + 1.0, "text": t, "label": "學員"}
             for i, t in enumerate(["美美說她明天會來", "阿強你先講", "小林今天請假", "我想到另一件事"])]
    wd.write_json(wd.speakers_path(root), {"sentences": sents})
    wd.write_json(personnames.people_path(root), {"人名": people})
    return root


def _p(name, alts=(), gender=None, real=None, i=0):
    p = {"id": f"P{i:03d}", "名字": name, "其他寫法": list(alts), "是誰": "學員", "行號": [i], "名冊本名": real}
    if gender:
        p["性別"] = gender
    return p


def test_parse_reply_gender_validated():
    reply = json.dumps({"人名": [
        {"名字": "甲", "是誰": "學員", "行號": [0], "性別": "女"},
        {"名字": "乙", "是誰": "學員", "行號": [1], "性別": "她"},
        {"名字": "丙", "是誰": "學員", "行號": [2]}]}, ensure_ascii=False)
    out = personnames.parse_reply(reply, 3)
    assert [p["性別"] for p in out] == ["女", "不確定", "不確定"]


def test_prompt_asks_gender():
    assert "性別" in personnames.PROMPT and "不確定" in personnames.PROMPT
    personnames.PROMPT.format(lines="x")   # 大括號跳脫沒壞


def test_fill_genders_only_missing_and_keeps_fields():
    root = _workdir([_p("美美", real="林小美", i=0), _p("阿強", gender="男", i=1), _p("小林", i=2)])
    asked = []

    def call(prompt, model):
        asked.append(prompt)
        return json.dumps({"性別": [{"名字": "美美", "性別": "女"}]}, ensure_ascii=False)   # 小林漏回

    res = personnames.fill_genders(root, call=call, log=lambda *_: None)
    assert res == {"補了": 2, "不確定": 1, "失敗": False}
    assert "阿強" not in asked[0] and "美美說她明天會來" in asked[0]
    got = {p["名字"]: p for p in wd.read_json(personnames.people_path(root))["人名"]}
    assert got["美美"]["性別"] == "女" and got["美美"]["id"] == "P000" and got["美美"]["行號"] == [0]
    assert got["阿強"]["性別"] == "男" and got["小林"]["性別"] == "不確定"
    # 都有性別了：不再問
    assert personnames.fill_genders(root, call=lambda *a: 1 / 0, log=lambda *_: None) == {"補了": 0, "不確定": 0, "失敗": False}
    # force：重問
    res = personnames.fill_genders(root, call=lambda p, m: '{"性別": [{"名字": "阿強", "性別": "女"}]}', log=lambda *_: None, force=True)
    assert res["補了"] == 3 and wd.read_json(personnames.people_path(root))["人名"][1]["性別"] == "女"


def test_fill_genders_failure_does_not_raise_or_write():
    root = _workdir([_p("美美")])
    before = personnames.people_path(root).read_text(encoding="utf-8")

    def boom(prompt, model):
        raise RuntimeError("斷線")

    assert personnames.fill_genders(root, call=boom, log=lambda *_: None)["失敗"] is True
    assert personnames.fill_genders(root, call=lambda p, m: "沒有 JSON", log=lambda *_: None)["失敗"] is True
    assert personnames.people_path(root).read_text(encoding="utf-8") == before


def test_ai_gender_rules():
    # 同一人幾種寫法都有把握、一致（名冊本名 林小美，美美／阿美是名冊其他寫法）
    root = _workdir([_p("美美", gender="女", i=0), _p("阿美", gender="不確定", i=1)])
    assert personnames.ai_gender(root, "林小美") == ("女", "AI 推測")
    # 有男有女 → 不一致
    root = _workdir([_p("美美", gender="女", i=0), _p("阿美", gender="男", i=1)])
    assert personnames.ai_gender(root, "林小美") == (None, "AI 推測不一致")
    # 都不確定
    root = _workdir([_p("美美", gender="不確定", i=0)])
    assert personnames.ai_gender(root, "林小美") == (None, "沒有 AI 推測")
    # 舊檔沒有欄位、或名字不在清單
    root = _workdir([_p("美美", i=0), _p("阿強", gender="男", i=1)])
    assert personnames.ai_gender(root, "林小美") == (None, "沒有 AI 推測")
    assert personnames.ai_gender(root, "沒這個人") == (None, "沒有 AI 推測")
    # 名冊外的名字：用名字本身或其他寫法比對
    assert personnames.ai_gender(root, "阿強") == ("男", "AI 推測")
    root = _workdir([_p("阿強", alts=["強哥"], gender="男", i=0)])
    assert personnames.ai_gender(root, "強哥") == ("男", "AI 推測")


def test_cli_genders_flag():
    from bookclub import cli

    root = _workdir([_p("阿強")])
    orig = personnames.fill_genders
    seen = {}
    personnames.fill_genders = lambda w, **kw: seen.update(kw) or {"補了": 1, "不確定": 0, "失敗": False}
    try:
        assert cli.main(["run", "people", str(root), "--genders", "--force"]) == 0
    finally:
        personnames.fill_genders = orig
    assert seen == {"force": True}


if __name__ == "__main__":
    n = 0
    for k, v in sorted(globals().items()):
        if k.startswith("test_") and callable(v):
            v()
            n += 1
    print(f"OK {n} 個測試通過")
