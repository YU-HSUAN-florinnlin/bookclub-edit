"""bookclub/profile.py（初始化設定、設定包）的測試：全部用暫存資料夾，不碰真的 ~/讀書會剪輯資料/。

獨立可跑：.venv/bin/python tests/test_profile.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401 — 10-01：這支測試建的暫存資料夾跑完自己清（要在 tempfile 之前）

import csv
import sys
import tempfile
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from bookclub import profile  # noqa: E402

ROSTER = "中文名,其他寫法,英文代號,聲線,性別\n王小美,小美,Amy,,女\n林阿明,,Tom,,男\n"


def _dir(files: dict[str, str]) -> Path:
    d = Path(tempfile.mkdtemp())
    for name, text in files.items():
        (d / name).write_text(text, encoding="utf-8")
    return d


def _rows(p: Path) -> list[dict]:
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_summary_shows_codes_not_names():
    d = _dir({"名冊.csv": ROSTER, "敏感詞.csv": "原詞,替代詞\n某公司,一家公司\n"})
    s = profile.summary(d)
    assert s["檔案"]["名冊.csv"]["筆數"] == 2 and s["檔案"]["名冊.csv"]["代號"] == ["Amy", "Tom"]
    assert "王小美" not in str(s) and "小美" not in str(s)
    assert s["檔案"]["發音對照表.csv"]["有檔案"] is False and s["匿名聲線"]["狀態"] == "還沒做"


def test_export_then_import_merges_and_lists_conflicts():
    a = _dir({"名冊.csv": ROSTER, "敏感詞.csv": "原詞,替代詞\n某公司,一家公司\n",
              "發音對照表.csv": "原字,生成用,原因,建立日期\n愉快,魚快,念偏,2026-09-25\n",
              "settings.toml": "[server]\nport = 8766\n"})
    out = profile.export_profile(a / "包.zip", root=a)
    with zipfile.ZipFile(out["檔案"]) as z:
        assert set(z.namelist()) == {"名冊.csv", "敏感詞.csv", "發音對照表.csv", "settings.toml", "說明.txt"}
    # 夥伴的電腦：名冊有一筆代號不同（衝突）、少一筆（新增）、敏感詞多一筆本機的；沒有結尾換行
    b = _dir({"名冊.csv": "中文名,其他寫法,英文代號,聲線,性別\n王小美,小美,Amelia,,女",
              "敏感詞.csv": "原詞,替代詞\n別家,另一家\n", "settings.toml": "[server]\nport = 9000\n"})
    r = profile.import_profile(out["檔案"], root=b)
    f = r["檔案"]
    assert f["名冊.csv"]["新增"] == 1 and len(f["名冊.csv"]["衝突"]) == 1
    c = f["名冊.csv"]["衝突"][0]
    assert c["鑰匙"] == "Amelia" and "王小美" not in str(c)                # 衝突用代號標示，不顯示本名
    roster = _rows(b / "名冊.csv")
    assert [x["英文代號"] for x in roster] == ["Amelia", "Tom"]              # 本機的保留、新的加在後面
    assert [x["原詞"] for x in _rows(b / "敏感詞.csv")] == ["別家", "某公司"]
    assert _rows(b / "發音對照表.csv")[0]["生成用"] == "魚快"                # 本機沒有的檔案整份放進來
    assert f["settings.toml"]["衝突"] and "9000" in (b / "settings.toml").read_text()
    # 再匯入一次：沒有新增，衝突一樣
    r2 = profile.import_profile(out["檔案"], root=b)
    assert r2["新增"] == 0 and r2["衝突數"] == r["衝突數"]


def test_import_rejects_non_profile_zip():
    d = Path(tempfile.mkdtemp())
    z = d / "x.zip"
    with zipfile.ZipFile(z, "w") as zz:
        zz.writestr("別的.txt", "x")
    try:
        profile.import_profile(z, root=d)
        raise AssertionError
    except ValueError:
        pass


def _run_all() -> int:
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, func in tests:
        try:
            func()
            print(f"✓ {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            import traceback

            traceback.print_exc()
            print(f"✗ {name}：{exc!r}")
    print(f"{len(tests) - failed}/{len(tests)} 通過")
    return 1 if failed else 0


def test_summary_counts_voices_in_candidate_folder():
    """10-01 走查：匿名聲線數的是第 4 步真的會用的（候選資料夾裡男 N、女 N，女 5 不用），不是最外層兩個暫定檔。"""
    d = _dir({})
    c = d / "聲線" / "候選_0928"
    c.mkdir(parents=True)
    for n in ("男1", "男2", "女1", "女5"):
        (c / f"{n}.wav").write_bytes(b"x")
        (c / f"{n}.txt").write_text("稿", encoding="utf-8")
    (d / "聲線" / "男聲_暫定.wav").write_bytes(b"x")
    s = profile.summary(d)
    assert s["匿名聲線"]["數量"] == 3 and "男聲 2 個" in s["匿名聲線"]["狀態"], s["匿名聲線"]



def _silent_wav(path: Path, seconds: float = 1.0, value: int = 0) -> None:
    """假的聲線檔：幾秒的靜音 wav（value 不同 → 內容不同）。"""
    import struct
    import wave

    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(struct.pack("<h", value) * int(16000 * seconds))


def _voice_dir(names=("男1", "男2", "女1", "女5")) -> Path:
    d = _dir({"名冊.csv": ROSTER})
    c = d / "聲線" / "候選_0928"
    for n in names:
        _silent_wav(c / f"{n}.wav")
        (c / f"{n}.txt").write_text(f"{n} 的稿", encoding="utf-8")
    _silent_wav(d / "聲線" / "男聲_暫定.wav")                       # 有候選時暫定的不帶
    (d / "聲線" / "男聲_暫定.txt").write_text("稿", encoding="utf-8")
    return d


def test_export_includes_voices_but_not_skipped():
    """10-03（#7）：設定包帶第 4 步會用的聲線與逐字稿，跳過不用的（女 5）與用不到的暫定聲線不帶。"""
    d = _voice_dir()
    out = profile.export_profile(d / "包.zip", root=d)
    with zipfile.ZipFile(out["檔案"]) as z:
        names = set(z.namelist())
        readme = z.read("說明.txt").decode("utf-8")
    for n in ("男1", "男2", "女1"):
        assert f"聲線/候選_0928/{n}.wav" in names and f"聲線/候選_0928/{n}.txt" in names, names
    assert not any("女5" in n for n in names) and not any("暫定" in n for n in names), names
    assert out["匿名聲線"] == {"男": 2, "女": 1}
    assert "匿名聲線：男 2 個、女 1 個" in readme


def test_export_falls_back_to_provisional_voice_when_gender_has_no_candidate():
    """某個性別沒有候選時才帶暫定聲線（跟 voice_pool 一樣）。"""
    d = _voice_dir(names=("女1",))
    out = profile.export_profile(d / "包.zip", root=d)
    with zipfile.ZipFile(out["檔案"]) as z:
        names = set(z.namelist())
    assert {"聲線/男聲_暫定.wav", "聲線/男聲_暫定.txt", "聲線/候選_0928/女1.wav"} <= names, names
    assert out["匿名聲線"] == {"男": 1, "女": 1}


def test_import_voices_into_empty_folder_gives_full_pool():
    from bookclub.students import voice_pool

    src = _voice_dir()
    out = profile.export_profile(src / "包.zip", root=src)
    dst = _dir({})
    r = profile.import_profile(out["檔案"], root=dst)
    v = r["匿名聲線"]
    assert v["男"] == 2 and v["女"] == 1 and v["新增"] == 6 and not v["衝突"], v
    assert "匿名聲線：男 2 個、女 1 個" in v["說明"]
    pool = voice_pool(dst / "聲線")
    assert [f.stem for f in pool["男"]] == ["男1", "男2"] and [f.stem for f in pool["女"]] == ["女1"], pool
    # 再匯入一次：內容一樣 → 全部略過
    r2 = profile.import_profile(out["檔案"], root=dst)
    assert r2["匿名聲線"]["新增"] == 0 and r2["匿名聲線"]["略過"] == 6 and not r2["匿名聲線"]["衝突"]


def test_import_keeps_local_voice_with_different_content_and_lists_conflict():
    src = _voice_dir()
    out = profile.export_profile(src / "包.zip", root=src)
    dst = _dir({})
    mine = dst / "聲線" / "候選_0928" / "男1.wav"
    _silent_wav(mine, value=7)
    before = mine.read_bytes()
    r = profile.import_profile(out["檔案"], root=dst)
    assert mine.read_bytes() == before                                     # 不覆蓋
    assert r["匿名聲線"]["衝突"] == ["聲線/候選_0928/男1.wav"], r["匿名聲線"]
    assert r["衝突數"] == 1 and "男1.wav" in r["匿名聲線"]["說明"]


def test_import_says_so_when_package_has_no_voices():
    a = _dir({"敏感詞.csv": "原詞,替代詞\n某公司,一家公司\n"})
    out = profile.export_profile(a / "包.zip", root=a)
    r = profile.import_profile(out["檔案"], root=_dir({}))
    assert r["匿名聲線"]["男"] == 0 and "設定包裡沒有" in r["匿名聲線"]["說明"]


def test_import_ignores_voice_paths_escaping_folder():
    """壞掉或惡意的 zip：聲線/../ 之類的路徑、不是 wav／txt 的檔，一律不寫。"""
    a = _dir({})
    zp = a / "壞.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("敏感詞.csv", "原詞,替代詞\n某,另\n")
        z.writestr("聲線/../外面.txt", "x")
        z.writestr("聲線/候選_0928/執行.sh", "x")
    dst = _dir({})
    r = profile.import_profile(zp, root=dst)
    assert not (dst / "外面.txt").exists() and not (dst / "聲線" / "候選_0928" / "執行.sh").exists()
    assert r["匿名聲線"]["新增"] == 0


# ---------- 10-03 第九批 #34：範例列、沒有匯入的欄位；#96：名冊重複寫法 ----------

TEMPLATE_ROSTER = "中文名,其他寫法,聲線,性別\n範例學員,範例同學,女聲A,女\n範例學員二,,男聲A,男\n"


def test_example_keys_come_from_template():
    assert profile.example_keys("名冊.csv") == {"範例學員", "範例學員二"}
    assert profile.example_keys("敏感詞.csv") == {"範例公司名稱", "範例地名"}
    assert profile.example_keys("發音對照表.csv") == set()     # 愉快→魚快 是真的念偏詞


def test_export_leaves_out_template_example_rows():
    a = _dir({"名冊.csv": TEMPLATE_ROSTER + "陳大文,大文,,男\n",
              "敏感詞.csv": "原詞,替代詞\n範例公司名稱,某公司\n範例地名,某地\n真公司,一家公司\n"})
    out = profile.export_profile(a / "包.zip", root=a)
    assert out["略過範例列"] == 4
    with zipfile.ZipFile(out["檔案"]) as z:
        roster = z.read("名冊.csv").decode("utf-8")
        sens = z.read("敏感詞.csv").decode("utf-8")
    assert "範例" not in roster and "陳大文" in roster and roster.startswith("中文名,其他寫法,聲線,性別")
    assert "範例" not in sens and "真公司" in sens
    assert "範例學員" in (a / "名冊.csv").read_text(encoding="utf-8")   # 本機的檔不動


def test_import_skips_example_rows_from_old_package():
    a = _dir({})
    zp = a / "舊.zip"
    with zipfile.ZipFile(zp, "w") as z:   # 舊版匯出的設定包：範例列跟著進去了
        z.writestr("名冊.csv", TEMPLATE_ROSTER + "陳大文,大文,,男\n")
    b = _dir({"名冊.csv": "中文名,其他寫法,聲線,性別\n"})          # 夥伴已經把範例列刪掉
    r = profile.import_profile(zp, root=b)
    f = r["檔案"]["名冊.csv"]
    assert f["新增"] == 1 and f["略過範例列"] == 2
    assert [x["中文名"] for x in _rows(b / "名冊.csv")] == ["陳大文"]
    assert any("範例列 2 筆" in n for n in r["提醒"])


def test_summary_counts_remaining_example_rows():
    d = _dir({"名冊.csv": TEMPLATE_ROSTER, "敏感詞.csv": "原詞,替代詞\n範例地名,某地\n"})
    s = profile.summary(d)
    assert s["檔案"]["名冊.csv"]["範例列"] == 2 and s["檔案"]["敏感詞.csv"]["範例列"] == 1
    assert s["檔案"]["發音對照表.csv"].get("範例列", 0) == 0


def test_import_lists_columns_missing_from_local_header():
    a = _dir({"名冊.csv": "中文名,其他寫法,英文代號,聲線,性別,備註\n陳大文,,David,,男,第二期\n",
              "敏感詞.csv": "原詞,替代詞\n某公司,一家公司\n"})
    out = profile.export_profile(a / "包.zip", root=a)
    b = _dir({"名冊.csv": "中文名,其他寫法,聲線,性別\n", "敏感詞.csv": "原詞,替代詞\n"})
    r = profile.import_profile(out["檔案"], root=b)
    d = r["檔案"]["名冊.csv"]["沒有匯入的欄位"]
    assert d["欄位"] == ["英文代號", "備註"] and "表頭沒有" in d["原因"]
    assert r["檔案"]["敏感詞.csv"]["沒有匯入的欄位"] is None
    assert any(n.startswith("名冊.csv：英文代號、備註 欄沒有匯入") for n in r["提醒"])
    assert "David" not in str(r) and "陳大文" not in str(r)            # 結果不帶代號內容、本名


def test_import_old_roster_code_column_says_why():
    a = _dir({"名冊.csv": ROSTER})
    out = profile.export_profile(a / "包.zip", root=a)
    b = _dir({"名冊.csv": "中文名,其他寫法,聲線,性別\n"})
    d = profile.import_profile(out["檔案"], root=b)["檔案"]["名冊.csv"]["沒有匯入的欄位"]
    assert d["欄位"] == ["英文代號"] and "第 3 步選" in d["原因"]


def test_import_into_empty_folder_drops_nothing():
    a = _dir({"名冊.csv": ROSTER})
    out = profile.export_profile(a / "包.zip", root=a)
    r = profile.import_profile(out["檔案"], root=_dir({}))
    assert r["檔案"]["名冊.csv"]["沒有匯入的欄位"] is None and r["提醒"] == []


def test_import_and_summary_warn_duplicate_spellings_by_row_number():
    a = _dir({"名冊.csv": "中文名,其他寫法,聲線,性別\n陳大文,小文,,男\n林小文,,,女\n"})
    out = profile.export_profile(a / "包.zip", root=a)
    b = _dir({"名冊.csv": "中文名,其他寫法,聲線,性別\n王小美,小美,,女\n"})
    r = profile.import_profile(out["檔案"], root=b)
    assert r["檔案"]["名冊.csv"]["重複寫法列"] == []                    # 「小文」跟「林小文」不是同一個寫法
    c = _dir({"名冊.csv": "中文名,其他寫法,聲線,性別\n王小美,小美,,女\n"})
    zp = c / "包.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("名冊.csv", "中文名,其他寫法,聲線,性別\n張小美,小美,,女\n")
    r = profile.import_profile(zp, root=c)
    assert r["檔案"]["名冊.csv"]["重複寫法列"] == [[2, 3]]            # 標題列算第 1 列
    note = [n for n in r["提醒"] if "同一個寫法" in n]
    assert note and "第 2、3 列" in note[0] and "小美" not in note[0]   # 只給列號，不給寫法（本名）
    s = profile.summary(c)
    assert s["檔案"]["名冊.csv"]["重複寫法列"] == [[2, 3]] and "小美" not in str(s["檔案"]["名冊.csv"])


def test_duplicate_rows_merge_same_row_groups():
    """同兩列有兩個寫法都重複（中文名與其他寫法都一樣）→ 只提醒一次。"""
    d = _dir({"名冊.csv": "中文名,其他寫法,聲線,性別\n王小美,小美,,女\n王小美,小美,,女\n"})
    assert profile.roster_duplicate_rows(d / "名冊.csv") == [[2, 3]]


def _only_csv_zip(extra: dict[str, bytes] | None = None) -> Path:
    zp = _dir({}) / "包.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("名冊補充.csv", "寫法,正確名字,性別\n小美,王小美,女\n")
        for n, b in (extra or {}).items():
            z.writestr(n, b)
    return zp


def test_voice_message_when_package_has_no_voices_depends_on_usable_local_voices():
    """#332：只匯入補充檔時，「這台本來就有」要看這台第 4 步用得到的聲線，不是有沒有 .wav。"""
    # 本機有可用聲線（男 N／女 N 加同名逐字稿）→ 本來就有
    dst = _voice_dir()
    v = profile.import_profile(_only_csv_zip(), root=dst)["匿名聲線"]
    assert "本來就有" in v["說明"] and v["新增"] == 0, v
    # 本機只有用不到的 .wav（沒有逐字稿、或名字不是男／女 N）→ 不能說本來就有
    dst = _dir({})
    _silent_wav(dst / "聲線" / "候選_0928" / "男1.wav")                 # 缺同名 .txt，第 4 步不用
    _silent_wav(dst / "聲線" / "雜音.wav")
    v = profile.import_profile(_only_csv_zip(), root=dst)["匿名聲線"]
    assert "本來就有" not in v["說明"] and "設定包裡沒有" in v["說明"], v
    # 設定包自己帶了不是男／女開頭的 wav，本機也沒有可用聲線 → 不能說本來就有
    dst = _dir({})
    v = profile.import_profile(_only_csv_zip({"聲線/候選_0928/雜音.wav": b"x"}), root=dst)["匿名聲線"]
    assert "本來就有" not in v["說明"] and "設定包裡沒有" in v["說明"] and v["男"] == 0 and v["女"] == 0, v
    # 設定包有帶聲線 → 照數量說，不提本來就有
    src = _voice_dir()
    out = profile.export_profile(src / "包.zip", root=src)
    v = profile.import_profile(out["檔案"], root=_voice_dir())["匿名聲線"]
    assert "本來就有" not in v["說明"] and "匿名聲線：男 2 個、女 1 個" in v["說明"], v
    # 本機什麼聲線都沒有、設定包也沒有 → 設定包裡沒有
    v = profile.import_profile(_only_csv_zip(), root=_dir({}))["匿名聲線"]
    assert "設定包裡沒有" in v["說明"] and "本來就有" not in v["說明"], v


if __name__ == "__main__":
    sys.exit(_run_all())
