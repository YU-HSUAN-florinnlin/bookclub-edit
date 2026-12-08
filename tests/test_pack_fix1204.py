"""1202-1 第二次修正（12/4）：對抗審查第二輪 s1–s9 都不再重現。

合成資料（tests/test_handoff.py 的假工作區），寫在系統暫存資料夾；不碰 ~/讀書會剪輯資料、不跑模型。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_pack_fix1204.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import test_handoff as th  # noqa: E402
import test_pack_all as tp  # noqa: E402
from bookclub import closing, handoff  # noqa: E402
from bookclub import workdir as wd  # noqa: E402

_DATA = th._DATA
WEB = REPO_ROOT / "bookclub" / "web"
NODE = shutil.which("node")


def _export(w: Path, prod_name: str, stamp: str = "20261201-100000", *, link: bool = True) -> Path:
    """模擬第 5 步按過「輸出成品」：最終成品是成品的硬連結（link=False＝複製），成品檢查檔記下 `輸出成品`。"""
    prod = w / "輸出" / prod_name
    fin = w / "輸出" / f"最終成品_{prod_name.removeprefix('成品_').removesuffix('.mp4')}_{stamp}.mp4"
    if link:
        os.link(prod, fin)
    else:
        shutil.copy2(prod, fin)
    chk = wd.read_json(w / "覆核" / "成品檢查.json")
    rec = {"檔案": f"輸出/{fin.name}", "來源": f"輸出/{prod_name}", "版本號": int(re.search(r"_v(\d+)_", prod_name).group(1))}
    chk["輸出成品"] = rec
    chk["輸出紀錄"] = [rec]
    wd.write_json(w / "覆核" / "成品檢查.json", chk)
    return fin


def _pack(w: Path, stage=handoff.STAGE5, **kw) -> handoff.PackJob:
    j = handoff.PackJob(w, Path(tempfile.mkdtemp()), stage, clean=True, hand_over=kw.pop("hand_over", True), kind="mac", data=_DATA, **kw)
    j.run()
    return j


def _newer_version(w: Path) -> Path:
    """之後又組裝出 v2，第 5 步正在看 v2。"""
    v2 = w / "輸出" / "成品_v2_0-3_sw.mp4"
    v2.write_bytes(os.urandom(210_000))
    chk = wd.read_json(w / "覆核" / "成品檢查.json")
    chk["成品影片"] = "輸出/成品_v2_0-3_sw.mp4"
    wd.write_json(w / "覆核" / "成品檢查.json", chk)
    return v2


# ---------------------------------------------------------------------------
# 必修 1：輸出過的最終成品一定進包（s1、s2）
# ---------------------------------------------------------------------------

def test_s1_final_export_same_as_current_goes_in_and_comes_back():
    """輸出的就是目前這一版：最終成品與成品是同一份資料，包裡只放一份、清單記同於；清掉後匯回，最終成品拿得到、第 5 步的輸出紀錄指得到；
    省下的空間硬連結只算一次。"""
    w, video = th._teacher()
    th._partner_stage5(w)
    prod = w / "輸出" / "成品_v1_0-3_sw.mp4"
    size = prod.stat().st_size
    fin = _export(w, prod.name)
    expect = handoff.move_out_plan(w, kind="mac", data=_DATA)["合計"] - size - 5_000   # 兩個名字都算會多一份成品；沒帶的嘗試聲音（5 KB）不清
    j = _pack(w)
    assert j.state == "已存好", (j.state, j.error, j.detail)
    m = handoff.read_manifest(j.dest)
    assert [f["路徑"] for f in m["檔案"] if f["路徑"].endswith(".mp4")] == ["輸出/成品_v1_0-3_sw.mp4"], "同一份資料只放一份"
    assert m["硬連結"] == [{"路徑": f"輸出/{fin.name}", "同於": "輸出/成品_v1_0-3_sw.mp4"}]
    assert j.saved == expect, ("硬連結只算一次", j.saved, expect)
    assert not prod.exists() and not fin.exists()
    ent = handoff.read_record(w)["交出"][-1]
    assert f"輸出/{fin.name}" in ent["包內"]
    back = th._import(j.dest, video, candidates=[w], confirm=True)
    assert back.state == "完成", (back.state, back.error)
    assert back.result["去哪一步"] == "step5"
    f2 = wd.read_json(w / "覆核" / "成品檢查.json")["輸出成品"]["檔案"]
    assert f2 == f"輸出/{fin.name}" and (w / f2).is_file(), "匯回後第 5 步輸出紀錄指得到檔"
    assert os.path.samestat(os.stat(w / f2), os.stat(prod)), "匯回後最終成品還是成品的硬連結"
    from bookclub import server as srv
    p, what, _stale = srv.final_target(w)
    assert p is not None and p.is_file(), (p, what)


def test_s2_final_export_of_older_version_survives():
    """輸出的是前一版（v1），之後組裝出 v2：v1 輸出過的最終成品照樣進包、清掉後匯回拿得到；v2 也在。"""
    w, video = th._teacher()
    th._partner_stage5(w)
    fin = _export(w, "成品_v1_0-3_sw.mp4")
    v2 = _newer_version(w)
    assert handoff.final_export(w)[0] == f"輸出/{fin.name}"
    items = handoff.pack_items(w, handoff.STAGE5)
    names = {it["相對路徑"] for it in items}
    assert f"輸出/{fin.name}" in names and "輸出/成品_v2_0-3_sw.mp4" in names
    j = _pack(w)
    assert j.state == "已存好", (j.state, j.error, j.detail)
    assert not fin.exists() and not v2.exists()
    back = th._import(j.dest, video, candidates=[w], confirm=True)
    assert back.state == "完成", (back.state, back.error)
    assert (w / "輸出" / fin.name).is_file() and v2.is_file(), "輸出過的那一版與目前這一版都回來"
    # 整批打包也一樣
    w2, _v2 = th._teacher()
    th._partner_stage5(w2)
    fin2 = _export(w2, "成品_v1_0-3_sw.mp4")
    _newer_version(w2)
    job = tp._job(Path(tempfile.mkdtemp()), [w2])
    job.run()
    m = handoff.read_manifest(job.folder / f"{closing.video_stem(w2)}.zip")
    assert any(f["路徑"] == f"輸出/{fin2.name}" for f in m["檔案"]), [f["路徑"] for f in m["檔案"]]
    assert not fin2.exists()


def test_s1_final_export_copy_not_link_and_label_version():
    """最終成品是複製（跨磁碟退回複製）時不是同一份資料：各放一份；輸出過那一版的標字版也一起帶。"""
    w, video = th._teacher()
    th._partner_stage5(w)
    label = w / "輸出" / "成品_v1_標字版.mp4"
    label.write_bytes(os.urandom(20_000))
    fin = _export(w, "成品_v1_0-3_sw.mp4", link=False)
    _newer_version(w)
    m_items = {it["相對路徑"]: it for it in handoff.pack_items(w, handoff.STAGE5)}
    assert not m_items[f"輸出/{fin.name}"].get("同於")
    assert "輸出/成品_v1_標字版.mp4" in m_items, "輸出過那一版的標字版也帶"


def test_final_export_missing_or_none_is_harmless():
    w, _v = th._teacher()
    th._partner_stage5(w)
    assert handoff.final_export(w) is None
    chk = wd.read_json(w / "覆核" / "成品檢查.json")
    chk["輸出成品"] = {"檔案": "輸出/最終成品_不存在.mp4", "來源": "輸出/成品_v1_0-3_sw.mp4"}
    wd.write_json(w / "覆核" / "成品檢查.json", chk)
    assert handoff.final_export(w) is None
    chk["輸出成品"] = {"檔案": "../跑出去.mp4"}
    wd.write_json(w / "覆核" / "成品檢查.json", chk)
    assert handoff.final_export(w) is None


def test_manifest_links_must_point_inside_the_package():
    w, _v = th._teacher()
    th._partner_stage5(w)
    _export(w, "成品_v1_0-3_sw.mp4")
    z = _pack(w, hand_over=False).dest
    bad = z.with_name("壞_" + z.name)
    with zipfile.ZipFile(z) as zin, zipfile.ZipFile(bad, "w") as zout:
        for it in zin.infolist():
            data = zin.read(it.filename)
            if it.filename == handoff.LIST_NAME:
                mm = json.loads(data.decode("utf-8"))
                mm["硬連結"][0]["同於"] = "../外面.mp4"
                data = json.dumps(mm, ensure_ascii=False).encode("utf-8")
            zout.writestr(it, data)
    try:
        handoff.read_manifest(bad)
        raise AssertionError("應該擋下")
    except handoff.HandoffError:
        pass


# ---------------------------------------------------------------------------
# 建議 1：清到一半當機後重抽的檔不再擋（s3）
# ---------------------------------------------------------------------------

def _half_cleaned(w: Path) -> Path:
    (w / "audio.flac").write_bytes(os.urandom(40_000))
    tmp = w / handoff.MOVE_DIR
    (tmp / "輸出").mkdir(parents=True)
    os.rename(w / "輸出" / "成品_v1_0-3_sw.mp4", tmp / "輸出" / "成品_v1_0-3_sw.mp4")
    os.rename(w / "audio.flac", tmp / "audio.flac")
    (w / "audio.flac").write_bytes(os.urandom(40_000))   # 打開這一集時重抽
    return tmp


def test_s3_reextracted_audio_does_not_block_pack():
    w, _v = th._teacher()
    th._partner_stage5(w)
    prod = w / "輸出" / "成品_v1_0-3_sw.mp4"
    digest = prod.read_bytes()
    tmp = _half_cleaned(w)
    again = (w / "audio.flac").read_bytes()   # 重抽回來的新音軌
    j = _pack(w)
    assert j.state == "已存好", (j.state, j.code, j.error)
    m = handoff.read_manifest(j.dest)
    pf = next(f for f in m["檔案"] if f["路徑"] == "輸出/成品_v1_0-3_sw.mp4")
    import hashlib
    assert pf["sha256"] == hashlib.sha256(digest).hexdigest(), "成品放回去、帶進新包"
    assert not tmp.exists() and again and not (w / "audio.flac").exists(), "放回去之後一起清掉（重抽的音軌丟掉一份、清一份）"
    # 全部專案打包一樣
    w2, _v2 = th._teacher()
    th._partner_stage5(w2)
    _half_cleaned(w2)
    job = tp._job(Path(tempfile.mkdtemp()), [w2])
    job.run()
    assert job.tally()["存好"] and not job.tally()["沒存好"], job.tally()


def test_s3_real_conflict_stops_with_its_own_code():
    """原位有別的成品／生成聲音（不能重建）：不刪、不蓋，停下來，代碼 P09（不是 P07），訊息說上次清到一半；單集也沒有「存好了」。"""
    w, _v = th._teacher()
    (w / handoff.MOVE_DIR / "輸出").mkdir(parents=True)
    (w / handoff.MOVE_DIR / "輸出" / "成品_x.mp4").write_bytes(b"a")
    (w / "輸出").mkdir(exist_ok=True)
    (w / "輸出" / "成品_x.mp4").write_bytes(b"b")
    try:
        handoff.restore_move_tmp(w)
        raise AssertionError("應該停下來")
    except handoff.HandoffError as e:
        assert e.code == "P09" and "上次清到一半" in str(e)
    assert (w / handoff.MOVE_DIR / "輸出" / "成品_x.mp4").read_bytes() == b"a" and (w / "輸出" / "成品_x.mp4").read_bytes() == b"b"
    j = _pack(w)
    assert j.state == "失敗" and j.code == "P09" and j.to_dict()["存好了"] is False and j.dest is None


def test_s3_rebuildable_kinds():
    assert handoff._rebuildable("audio.flac") and handoff._rebuildable("web快取/a.wav")
    assert handoff._rebuildable("生成/_嘗試快取.json") and handoff._rebuildable("輸出/處理前後/a.wav")
    assert not handoff._rebuildable("輸出/成品_v1_0-3_sw.mp4") and not handoff._rebuildable("生成/老師/S001_放回時間格.wav")


# ---------------------------------------------------------------------------
# 建議 2：已移出的集數不接回、不能再打包（s8）
# ---------------------------------------------------------------------------

def test_s8_moved_episode_cannot_be_packed_again_and_not_recalled():
    w, video = th._teacher()
    th._partner_stage5(w)
    j1 = _pack(w, hand_over=False)
    assert j1.state == "已存好" and handoff.moved_out(w)
    first = dict(handoff.moved_out(w))
    j2 = _pack(w)
    assert j2.state == "失敗" and "已經打包、清掉了" in j2.error and j2.dest is None, (j2.state, j2.error)
    assert handoff.moved_out(w)["路徑"] == first["路徑"], "已移出還指著有成品的那一包"
    assert len(handoff.read_record(w)["交出"]) == 1
    # 伺服器重開：目前專案是已移出的那一集就不接回
    from bookclub import server as srv
    wd.write_json(_DATA / "專案清單.json", {"專案": [str(w)], "目前": str(w)})
    assert srv.recall_current() is None
    # 還沒移出的照舊接回
    w2, _v2 = th._teacher()
    wd.write_json(_DATA / "專案清單.json", {"專案": [str(w2)], "目前": str(w2)})
    assert srv.recall_current() == w2
    # 匯回自己的包之後又能打包
    back = th._import(j1.dest, video, candidates=[w], confirm=True)
    assert back.state == "完成" and not handoff.moved_out(w)


def test_s8_server_state_and_pack_refuse_moved():
    import test_pack_all_server as ts
    w, _v = th._teacher()
    th._partner_stage5(w)
    ts._register([w])
    httpd, base = ts._serve(w)
    try:
        assert ts._call(base, "/api/handoff/state")[1]["可以打包"]["第5步"] is None
        _pack(w, hand_over=False)
        st = ts._call(base, "/api/handoff/state")[1]
        assert "已經打包、清掉了" in st["可以打包"]["第5步"] and "已經打包、清掉了" in st["可以打包"]["第3步"], st["可以打包"]
        code, body = ts._call(base, "/api/handoff/pack", {"段": "第5步", "路徑": tempfile.mkdtemp()})
        assert code in (400, 409), (code, body)
    finally:
        httpd.shutdown()
        httpd.server_close()


# ---------------------------------------------------------------------------
# 建議 3：先記「已移出」再刪暫存
# ---------------------------------------------------------------------------

def test_s_record_written_before_tmp_removed():
    """搬完、還沒刪暫存就當機：已移出已經記了，指著有成品的包；下次看到暫存資料夾直接刪（不放回、不當成沒清完）。"""
    w, _v = th._teacher()
    th._partner_stage5(w)
    real_rmtree = shutil.rmtree
    seen = {}

    def boom(path, *a, **k):
        if Path(path).name == handoff.MOVE_DIR:
            seen["moved"] = handoff.moved_out(w)
            raise KeyboardInterrupt("當機")
        return real_rmtree(path, *a, **k)

    handoff.shutil.rmtree = boom
    try:
        try:
            _pack(w)
        except KeyboardInterrupt:
            pass
    finally:
        handoff.shutil.rmtree = real_rmtree
    assert seen["moved"] and seen["moved"]["檔名"], "刪暫存之前已經記了已移出"
    tmp = w / handoff.MOVE_DIR
    assert tmp.is_dir() and any(tmp.rglob("成品_*.mp4")), "當機後暫存還在、成品在裡面"
    rec = handoff.read_record(w)
    assert rec["已移出"]["路徑"] and Path(rec["已移出"]["路徑"]).is_file()
    handoff.restore_move_tmp(w)
    assert not tmp.exists() and not list((w / "輸出").glob("成品_*.mp4")), "已移出：直接刪暫存，不放回去"


def test_import_after_leftover_tmp_removes_it():
    w, video = th._teacher()
    th._partner_stage5(w)
    j = _pack(w)
    (w / handoff.MOVE_DIR / "輸出").mkdir(parents=True)
    (w / handoff.MOVE_DIR / "輸出" / "成品_v1_0-3_sw.mp4").write_bytes(b"old")
    back = th._import(j.dest, video, candidates=[w], confirm=True)
    assert back.state == "完成" and not (w / handoff.MOVE_DIR).exists()
    assert (w / "輸出" / "成品_v1_0-3_sw.mp4").stat().st_size > 1000


# ---------------------------------------------------------------------------
# 小 2：沒有可清的檔（s9）
# ---------------------------------------------------------------------------

def test_s9_nothing_to_clean_still_moves_out():
    w, _v = th._teacher()
    plan = handoff.move_out_plan(w, kind="mac", data=_DATA)
    for r in plan["檔案"]:
        p = w / r["相對路徑"]
        if p.is_file():
            p.unlink()
    assert not handoff.move_out_plan(w, kind="mac", data=_DATA)["檔案"]
    j = _pack(w, handoff.STAGE3)
    assert j.state == "已存好", (j.state, j.code, j.error)
    assert handoff.moved_out(w) and handoff.handed_over(w) and j.saved == 0


# ---------------------------------------------------------------------------
# 小 1、小 4：畫面文字依代碼；P07 標題
# ---------------------------------------------------------------------------

def test_small1_p07_title_follows_whether_zip_exists():
    src = (WEB / "handoff.js").read_text(encoding="utf-8")
    assert 'job["代碼"] === "P07"' not in src and 'job["存好了"]' in src
    # 後端：打包開始前的 P07（P09）沒有存好；清不掉的 P07 有存好
    w, _v = th._teacher()
    j = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE3, clean=True, hand_over=True, kind="mac", data=_DATA,
                        busy=lambda: "第 4 步正在跑，跑完才能清。")
    j.run()
    assert j.code == "P07" and j.to_dict()["存好了"] is True
    w2, _v2 = th._teacher()
    (w2 / handoff.MOVE_DIR / "輸出").mkdir(parents=True)
    (w2 / handoff.MOVE_DIR / "輸出" / "成品_x.mp4").write_bytes(b"a")
    (w2 / "輸出").mkdir(exist_ok=True)
    (w2 / "輸出" / "成品_x.mp4").write_bytes(b"b")
    j2 = _pack(w2)
    assert j2.state == "失敗" and j2.to_dict()["存好了"] is False


def test_small4_fail_line_follows_code():
    if not NODE:
        return
    src = (WEB / "batch.js").read_text(encoding="utf-8")
    m = re.search(r"^function bpFailLine\(.*?^\}\n", src, re.S | re.M)
    code = m.group(0) + """
const rows = [["P04", {}], ["P05", {"訊息": "存的地方不能寫入（沒有權限或唯讀），換個位置再試。"}], ["P07", {}], ["P09", {}], ["P06", {}], ["P08", {}]];
console.log(JSON.stringify(rows.map(([c, x]) => bpFailLine({代碼: c, ...x}))));"""
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30)
    lines = json.loads(out.stdout.strip())
    assert "空間不夠" in lines[0] and "不能寫入" in lines[1] and "影片都還在" in lines[2] and "上次清到一半" in lines[3]
    assert len(set(lines)) == len(lines) and not any("D 槽" in x for x in lines), lines
    assert "D 槽沒接好或空間不夠" not in src


def test_small4_p05_source_unreadable_says_so():
    w, _v = th._teacher()
    th._partner_stage5(w)
    prod = w / "輸出" / "成品_v1_0-3_sw.mp4"
    prod.chmod(0)
    try:
        j = _pack(w)
    finally:
        prod.chmod(0o644)
    assert j.state == "失敗" and j.code == "P05", (j.state, j.code, j.error)
    assert "這一集有一個檔案讀不到" in j.error and "存的地方" not in j.error
    # 存放位置寫不進去：照舊
    out = Path(tempfile.mkdtemp())
    out.chmod(0o500)
    try:
        j2 = handoff.PackJob(w, out, handoff.STAGE5, clean=True, hand_over=True, kind="mac", data=_DATA)
        j2.run()
    finally:
        out.chmod(0o700)
    assert j2.code == "P05" and "存的地方不能寫入" in j2.error, (j2.code, j2.error)


# ---------------------------------------------------------------------------
# 小 3：空間預估算進暫存
# ---------------------------------------------------------------------------

def test_small3_single_pack_size_counts_leftover_tmp():
    w, _v = th._teacher()
    th._partner_stage5(w)
    assert handoff.tmp_bytes(w) == 0
    _half_cleaned(w)
    assert handoff.tmp_bytes(w) >= 200_000
    srcs = (REPO_ROOT / "bookclub" / "server.py").read_text(encoding="utf-8")
    assert "handoff.tmp_bytes(self.workdir)" in srcs


# ---------------------------------------------------------------------------
# 小 5：共用原片複本（早停集數也算「別的專案在用」）
# ---------------------------------------------------------------------------

def test_small5_shared_copy_between_two_early_stopped_episodes():
    root = Path(tempfile.mkdtemp())
    data = root / "資料"
    (data / "影片").mkdir(parents=True)
    vid = data / "影片" / "共用.mp4"
    vid.write_bytes(os.urandom(5000))
    ws = []
    for n in ("甲", "乙"):
        w = root / f"專案{n}" / "共用_剪輯工作區"
        w.mkdir(parents=True)
        wd.write_json(w / "逐字稿.json", {})
        ws.append(w)
    wd.write_json(data / "專案清單.json", {"專案": [str(w) for w in ws]})
    # 兩集的逐字稿都記同一支複本：用 video_candidates 讀得到的來源
    from unittest import mock
    with mock.patch.object(wd, "video_candidates", lambda w: [str(vid)]):
        row_a = closing._video_copy_row(ws[0], "wsl", data, video=vid)
    assert row_a is None, "乙也還要用這支複本（早停、沒有分析結果）：刪甲不能把它刪掉"
    with mock.patch.object(wd, "video_candidates", lambda w: [str(vid)] if w == ws[0] else []):
        row_b = closing._video_copy_row(ws[0], "wsl", data, video=vid)
    assert row_b is not None, "沒有別的專案在用就列出來"


def test_progress_counts_only_synced_bytes():
    """12/8 宇軒在隨身碟實按：寫入先放在記憶體，進度條比實際快、停止要等幾分鐘。現在每 SYNC_BYTES 要求系統真的寫進去，
    進度（已存位元組）只算已經寫進去的；最後一段也會寫進去再算。"""
    from unittest import mock
    w, video = th._teacher()
    th._partner_stage5(w)
    seen = []
    holder = {}
    real = handoff._sync

    def spy(zf):
        real(zf)
        seen.append(holder["j"].bytes_done)
    with mock.patch.object(handoff, "SYNC_BYTES", 50_000), mock.patch.object(handoff, "_sync", spy):
        j = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE5, clean=False, kind="mac", data=_DATA)
        holder["j"] = j
        j.run()
    assert j.state == "已存好", (j.state, j.error, j.detail)
    assert len(seen) >= 3, "大檔要分段寫進去"
    assert seen == sorted(seen), "進度只會往前"
    assert j.bytes_done == j.bytes_total, (j.bytes_done, j.bytes_total)
    handoff._sync(object())   # 不是真的檔案也不會出錯


def test_sync_swallows_only_unsupported_but_write_errors_stop_the_pack():
    """審查必修 1：_sync 只吞「不支援」；空間滿了（ENOSPC）這類真的寫入錯誤照丟，打包變失敗、有代碼、這一集不清。"""
    import errno
    import io
    from unittest import mock

    class Fp:
        def __init__(self, err):
            self.err = err

        def flush(self):
            if self.err is not None:
                raise self.err

        def fileno(self):
            return 99

    class Zf:
        def __init__(self, err):
            self.fp = Fp(err)

    for e in (AttributeError(), ValueError("closed"), io.UnsupportedOperation(), OSError(errno.EINVAL, "x"),
              OSError(errno.ENOTSUP, "x"), OSError(errno.EOPNOTSUPP, "x")):
        with mock.patch.object(handoff.os, "fsync", lambda fd: None):
            handoff._sync(Zf(e))   # 不支援：不丟
    for code in (errno.ENOSPC, errno.EIO):
        try:
            handoff._sync(Zf(OSError(code, "寫不進去")))
        except OSError:
            pass
        else:
            raise AssertionError(f"errno {code} 不該被吞掉")
    # 整條：flush 丟 ENOSPC → PackJob（clean=True）失敗、有代碼、工作區沒被清
    w, video = th._teacher()
    th._partner_stage5(w)
    real = handoff._sync
    with mock.patch.object(handoff, "_sync", lambda zf: real(Zf(OSError(errno.ENOSPC, "空間滿了")))):
        j = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE5, clean=True, kind="mac", data=_DATA)
        j.run()
    assert j.state == "失敗" and j.code in ("P04", "P05"), (j.state, j.code, j.error)
    assert handoff.moved_out(w) is None, "沒存好，不能記成已移出"
    assert wd.video_candidates(w) or video.exists(), "影片還在"
    assert any((w / "輸出").glob("成品_v1*")), "成品還在"


def _scripted_batch(plan: dict, script: dict):
    """假的 episode_plan 與 PackJob：路徑 → 現場結果。plan 值是略過碼（None＝可打包）；script 值是 存好／沒存好／停止。
    回 (開一個 BatchJob 的函式, 還原函式)。真的 BatchJob._pack_one 照跑。"""
    from unittest import mock

    holder = {}

    class FakePack:
        def __init__(self, w, folder, stage, **kw):
            self.w, self.state, self.code, self.error, self.detail = str(w), "等待", None, None, None
            self.dest, self.saved, self.running = None, 0, False

        def cancel(self):
            pass

        def run(self):
            how = script[self.w]
            if how == "停止":
                holder["job"].cancel()
                self.state = "停止"
            elif how == "存好":
                self.state = "已存好"
            else:
                self.state, self.code, self.error = "失敗", "P04", "存不進去"

    def fake_plan(d):
        code = plan.get(str(d))
        return {"路徑": str(d), "名稱": Path(d).name, "打包": code is None, "段": "第3步", "種類": "只有紀錄",
                "原因": code, "略過碼": code}

    def make(paths, prev=None):
        job = handoff.BatchJob(Path(tempfile.mkdtemp()), [Path(x) for x in paths], keep_awake=False, kind="mac", data=_DATA, prev=prev)
        holder["job"] = job
        return job

    patches = [mock.patch.object(handoff, "episode_plan", fake_plan), mock.patch.object(handoff, "PackJob", FakePack)]
    for pt in patches:
        pt.start()
    return make, lambda: [pt.stop() for pt in patches]


def test_batch_numbers_done_this_time_and_left():
    """審查必修 2、建議 3：後端算好「這次已完成」（進度分子）與「還沒打包」；重試時分子不累加、上一輪沒做的接過來；現場跳過不算沒打包。"""
    # 情境一：4 集，1 存好、2 沒存好、3 按停止（4 沒碰到）→ 再試一次第 2 集，存好
    make, undo = _scripted_batch({}, {"/e1": "存好", "/e2": "沒存好", "/e3": "停止", "/e4": "存好"})
    try:
        a = make(["/e1", "/e2", "/e3", "/e4"])
        a.run()
        d = a.to_dict()
        assert (d["狀態"], d["這次已完成"], d["還沒打包"], d["已完成"]) == ("停止", 1, 2, 1), d
    finally:
        undo()
    make2, undo_b = _scripted_batch({}, {"/e2": "存好"})   # 重試：第 2 集這次存好
    try:
        b = make2(["/e2"], prev=a)
        b.run()
        d = b.to_dict()
        assert d["共幾集"] == 1 and d["這次已完成"] == 1, f"分子不能大於分母：{d}"
        assert d["已完成"] == 2, "累計（停止確認視窗用）照舊"
        assert d["還沒打包"] == 2, f"上一輪沒做的第 3、4 集要接過來：{d}"
    finally:
        undo_b()
    # 情境二：重試的那一集又沒存好、又按停止 → 這次已完成 0，還沒打包仍帶著上一輪的
    make, undo = _scripted_batch({}, {"/e1": "存好", "/e2": "存好", "/e3": "存好", "/e4": "沒存好", "/e5": "停止"})
    try:
        a = make(["/e1", "/e2", "/e3", "/e4", "/e5", "/e6"])
        a.run()
        assert (a.to_dict()["這次已完成"], a.to_dict()["還沒打包"]) == (3, 2)
    finally:
        undo()
    make, undo = _scripted_batch({}, {"/e4": "停止"})
    try:
        b = make(["/e4"], prev=a)
        b.run()
        d = b.to_dict()
        assert (d["共幾集"], d["這次已完成"], d["還沒打包"]) == (1, 0, 3), f"e4 沒做完＋e5、e6：{d}"
    finally:
        undo()
    # 情境三：5 集，第 1 集現場跳過（已移出）、第 2 集存好、第 3 集按停止 → 沒做的是 e3～e5，共 3 集
    make, undo = _scripted_batch({"/e1": "已移出"}, {"/e2": "存好", "/e3": "停止", "/e4": "存好", "/e5": "存好"})
    try:
        a = make(["/e1", "/e2", "/e3", "/e4", "/e5"])
        a.run()
        d = a.to_dict()
        assert (d["這次已完成"], d["還沒打包"]) == (1, 3), d
        assert not a.skipped, "已移出不列進這次不打包"
    finally:
        undo()
    # 情境四：現場跳過（未分析完）也算處理過，不會被算成還沒打包；全部做完時還沒打包是 0
    make, undo = _scripted_batch({"/e1": "已交出去"}, {"/e2": "存好"})
    try:
        a = make(["/e1", "/e2"])
        a.run()
        d = a.to_dict()
        assert (d["狀態"], d["這次已完成"], d["還沒打包"], d["跳過"]) == ("已完成", 1, 0, 1), d
    finally:
        undo()


def test_batch_web_uses_backend_numbers():
    """前端不自己減：進度字用「這次已完成」，停止後的「還有 N 集」用後端的「還沒打包」。"""
    js = (Path(__file__).resolve().parent.parent / "bookclub" / "web" / "batch.js").read_text(encoding="utf-8")
    assert 'job["這次已完成"]' in js and 'job["還沒打包"]' in js
    assert 'job["共幾集"] || 0) - res' not in js


if __name__ == "__main__":
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for name, fn in tests:
        fn()
        print(f"✓ {name}")
    print(f"全部 {len(tests)} 個通過")
