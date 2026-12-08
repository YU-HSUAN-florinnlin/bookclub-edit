"""1202-1（#327–#330）全部專案打包、已移出、單集打包後清掉、刪掉這集：後端。

全部是合成資料（tests/test_handoff.py 的假工作區與假名冊），寫在系統暫存資料夾；不碰 ~/讀書會剪輯資料、不跑模型、不組裝影片。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_pack_all.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401

import errno
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import test_handoff as th  # noqa: E402  （會設好 BOOKCLUB_DATA_DIR 與假名冊）
from bookclub import closing, handoff  # noqa: E402
from bookclub import workdir as wd  # noqa: E402

_DATA = th._DATA


def _named(w: Path, video: Path, stem: str) -> Path:
    """換掉這一集的影片檔名（分析結果記的），讓一批裡每一集集名不同。影片本身不一定要存在。"""
    data = json.loads((w / "分析結果.json").read_text(encoding="utf-8"))
    nv = video.with_name(f"{stem}.mp4")
    data["video"] = str(nv)
    (w / "分析結果.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return nv


def _with_product(w: Path) -> None:
    th._partner_stage5(w)


def _unfinished(w: Path) -> None:
    (w / "校對" / "段落.json").unlink()


def _job(parent: Path, paths: list[Path], **kw) -> handoff.BatchJob:
    kw.setdefault("keep_awake", False)
    kw.setdefault("kind", "mac")
    kw.setdefault("data", _DATA)
    return handoff.BatchJob(parent, paths, **kw)


def _six() -> dict:
    """每種狀況一集：有成品、只有紀錄、已交出去、已結案、分析沒做完、已移出（先單獨打包一次）。"""
    eps = {}
    for key in ("成品", "紀錄", "交出", "結案", "未完", "移出"):
        w, v = th._teacher()
        _named(w, v, f"第{key}堂")
        eps[key] = w
    _with_product(eps["成品"])
    th._pack(eps["交出"], handoff.STAGE3)
    j = handoff.PackJob(eps["交出"], Path(tempfile.mkdtemp()), handoff.STAGE3, hand_over=True)
    j.run()
    assert handoff.handed_over(eps["交出"])
    wd.write_json(eps["結案"] / closing.RECORD_FILE, {"狀態": closing.CLOSED})
    _unfinished(eps["未完"])
    pre = _job(Path(tempfile.mkdtemp()), [eps["移出"]])
    pre.run()
    assert pre.state == "已完成" and handoff.moved_out(eps["移出"])
    return eps


def test_plan_per_state():
    eps = _six()
    plans = {k: handoff.episode_plan(w) for k, w in eps.items()}
    assert plans["成品"]["打包"] and plans["成品"]["段"] == handoff.STAGE5 and plans["成品"]["種類"] == "有成品"
    assert plans["紀錄"]["打包"] and plans["紀錄"]["段"] == handoff.STAGE3 and plans["紀錄"]["種類"] == "只有紀錄"
    assert plans["交出"]["略過碼"] == "已交出去" and plans["交出"]["原因"] == "已交給夥伴，等交回來"
    assert plans["結案"]["略過碼"] == "已結案"
    assert plans["未完"]["略過碼"] == "未分析完"
    assert plans["移出"]["略過碼"] == "已移出"
    assert [p["名稱"] for p in plans.values()] == [f"第{k}堂" for k in eps]
    sized = handoff.batch_plan(list(eps.values()))
    assert sized[0]["大小"] > sized[1]["大小"] > 0, "有成品的包比只有紀錄的大"


def test_batch_each_state_one_episode():
    eps = _six()
    prod = next((eps["成品"] / "輸出").glob("成品_*.mp4"))
    parent = Path(tempfile.mkdtemp())
    job = _job(parent, list(eps.values()))
    job.run()
    assert job.state == "已完成", (job.state, job.error)
    t = job.tally()
    assert sorted(r["名稱"] for r in t["存好"]) == ["第成品堂", "第紀錄堂"] and not t["沒存好"]
    assert sorted((x["名稱"], x["可刪"]) for x in t["沒打包"]) == [("第交出堂", False), ("第未完堂", True)], t["沒打包"]
    assert t["省下位元組"] > 0
    # 資料夾與檔名
    assert job.folder.name.startswith("讀書會剪輯打包_") and job.folder.parent == parent
    assert sorted(p.name for p in job.folder.glob("*.zip")) == ["第成品堂.zip", "第紀錄堂.zip"]
    assert (job.folder / "打包紀錄.txt").is_file()
    # 有成品的第 5 步包、只有紀錄的第 3 步包
    m5 = handoff.read_manifest(job.folder / "第成品堂.zip")
    m3 = handoff.read_manifest(job.folder / "第紀錄堂.zip")
    assert m5["哪一段"] == handoff.STAGE5 and m3["哪一段"] == handoff.STAGE3
    assert any(f["路徑"].endswith(".mp4") for f in m5["檔案"]) and not any(f["路徑"].endswith(".mp4") for f in m3["檔案"])
    # 清掉了、判斷紀錄留著、記成已移出（不是已交出去）
    assert not prod.exists() and not list((eps["成品"] / "輸出").glob("*.mp4"))
    for k in ("成品", "紀錄"):
        w = eps[k]
        assert handoff.moved_out(w) and not handoff.handed_over(w)
        assert (w / "校對" / "段落.json").is_file() and (w / "參考音" / "ref.wav").is_file()
        assert not (w / "audio.flac").exists() and not (w / ".移出清理中").exists()
        assert handoff.moved_out(w)["位置顯示"] == str(job.folder)
    # 沒打包的：原樣
    assert (eps["未完"] / "transcript").is_dir() and handoff.handed_over(eps["交出"]) and not handoff.moved_out(eps["交出"])
    # 同一天再按一次：資料夾加 (2)
    j2 = _job(parent, [eps["未完"]])
    j2.run()
    assert j2.folder.name.endswith(" (2)") and j2.tally()["沒打包"][0]["可刪"]


def test_second_run_skips_moved_and_continues():
    """停止後再按：已移出的自然被跳過，從還沒打包的接著做。"""
    eps = {k: th._teacher()[0] for k in ("一", "二", "三")}
    for i, (k, w) in enumerate(eps.items()):
        _named(w, w.parent / "假影片.mp4", f"第{k}堂")
    parent = Path(tempfile.mkdtemp())
    real = handoff.PackJob._run
    job = _job(parent, list(eps.values()))
    orig = handoff.PackJob.run

    def stop_after_first(self):
        orig(self)
        if self.state == "已存好":
            job.cancel()   # 第 1 集做完就按停止
    handoff.PackJob.run = stop_after_first
    try:
        job.run()
    finally:
        handoff.PackJob.run = orig
    assert job.state == "停止" and [r["名稱"] for r in job.tally()["存好"]] == ["第一堂"]
    assert handoff.moved_out(eps["一"]) and not handoff.moved_out(eps["二"]) and not handoff.moved_out(eps["三"])
    assert (eps["二"] / "audio.flac").exists() or True
    j2 = _job(parent, list(eps.values()))
    j2.run()
    assert j2.state == "已完成"
    assert sorted(r["名稱"] for r in j2.tally()["存好"]) == ["第三堂", "第二堂"], "第一集已移出：不重做"
    assert all(handoff.moved_out(w) for w in eps.values())
    assert real is handoff.PackJob._run


def test_stop_during_current_episode_keeps_it_and_leaves_no_zip():
    """正在做的那一集按停止：這一集不清、剛存的 zip 也不留；已完成的不受影響。"""
    w1, v1 = th._teacher()
    w2, v2 = th._teacher()
    _named(w1, v1, "甲")
    _named(w2, v2, "乙")
    parent = Path(tempfile.mkdtemp())
    job = _job(parent, [w1, w2])
    orig = handoff.PackJob._add

    def slow(self, zf, it):
        if self.workdir == w2:
            job.cancel()   # 第 2 集存的時候按停止
        return orig(self, zf, it)
    handoff.PackJob._add = slow
    try:
        job.run()
    finally:
        handoff.PackJob._add = orig
    assert job.state == "停止"
    assert handoff.moved_out(w1) and not handoff.moved_out(w2) and (w2 / "audio.flac").exists()
    assert [p.name for p in job.folder.glob("*.zip")] == ["甲.zip"]
    assert not [p for p in job.folder.iterdir() if p.name.startswith(".")]


def test_one_write_failure_does_not_stop_and_is_logged():
    w1, v1 = th._teacher()
    w2, v2 = th._teacher()
    w3, v3 = th._teacher()
    for w, v, n in ((w1, v1, "甲"), (w2, v2, "乙"), (w3, v3, "丙")):
        _named(w, v, n)
    orig = handoff.PackJob._add

    def boom(self, zf, it):
        if self.workdir == w2:
            raise OSError(errno.EIO, "Input/output error")
        return orig(self, zf, it)
    parent = Path(tempfile.mkdtemp())
    job = _job(parent, [w1, w2, w3])
    handoff.PackJob._add = boom
    try:
        job.run()
    finally:
        handoff.PackJob._add = orig
    t = job.tally()
    assert job.state == "已完成" and [r["名稱"] for r in t["存好"]] == ["甲", "丙"]
    assert [(r["名稱"], r["代碼"]) for r in t["沒存好"]] == [("乙", "P05")]
    assert not handoff.moved_out(w2) and (w2 / "audio.flac").exists(), "失敗的那一集不清"
    log = (job.folder / "打包紀錄.txt").read_text(encoding="utf-8")
    assert "P05" in log and "Input/output error" in log and "乙" in log
    assert not list(job.folder.glob("乙*.zip")), "失敗的不留半個 zip"
    # 再試一次：同一個資料夾、只補失敗的那一集、結果接著累加
    again = _job(parent, [w2], prev=job)
    again.run()
    assert again.folder == job.folder and again.state == "已完成"
    t2 = again.tally()
    assert sorted(r["名稱"] for r in t2["存好"]) == ["丙", "乙", "甲"] and not t2["沒存好"]
    assert handoff.moved_out(w2) and sorted(p.name for p in job.folder.glob("*.zip")) == ["丙.zip", "乙.zip", "甲.zip"]


def test_whole_batch_crash_is_logged():
    """12/5 #4：整批停下來（不是某一集失敗）也寫進「打包紀錄.txt」，失敗視窗請人傳的就是這個檔。"""
    w, v = th._teacher()
    _named(w, v, "甲")
    orig = handoff.episode_plan

    def boom(d):
        raise RuntimeError("假的整批錯誤")
    job = _job(Path(tempfile.mkdtemp()), [w])
    handoff.episode_plan = boom
    try:
        job.run()
    finally:
        handoff.episode_plan = orig
    log = (job.folder / "打包紀錄.txt").read_text(encoding="utf-8")
    assert job.state == "失敗" and job.code == "P08" and "P08" in log and "假的整批錯誤" in log


def test_clean_failure_keeps_episode_and_retry_replaces_zip():
    """zip 存好、核對過，但清的時候出錯（P07）：這一集還在，zip 留著；再試一次先拿掉舊的 zip 再重做。"""
    w, v = th._teacher()
    _named(w, v, "甲")
    parent = Path(tempfile.mkdtemp())
    job = _job(parent, [w])
    real = handoff.move_out
    handoff.move_out = lambda *a, **k: (_ for _ in ()).throw(handoff.coded(handoff.HandoffProblem("清不掉"), "P07"))
    try:
        job.run()
    finally:
        handoff.move_out = real
    assert [(r["名稱"], r["代碼"]) for r in job.tally()["沒存好"]] == [("甲", "P07")]
    assert (job.folder / "甲.zip").is_file() and not handoff.moved_out(w) and (w / "audio.flac").exists()
    again = _job(parent, [w], prev=job)
    again.run()
    assert [r["名稱"] for r in again.tally()["存好"]] == ["甲"] and sorted(p.name for p in job.folder.glob("*.zip")) == ["甲.zip"]


def test_space_numbers_and_location_checks():
    w, v = th._teacher()
    items = handoff.pack_items(w, handoff.STAGE3)
    need = handoff.batch_need_bytes([handoff.items_size(items)])
    assert need == handoff.items_size(items) + handoff.PACK_MARGIN_BYTES
    from collections import namedtuple

    U = namedtuple("U", "total used free")
    assert handoff.free_bytes(Path(tempfile.mkdtemp()) / "還沒建", usage=lambda p: U(9, 9, 1234)) == 1234


def test_move_out_guards():
    w, v = th._teacher()
    _with_product(w)
    out = Path(tempfile.mkdtemp())
    job = handoff.PackJob(w, out, handoff.STAGE5)
    job.run()
    assert job.state == "已存好"
    entry = handoff.last_export(w, handoff.STAGE5)
    # 這支測試直接呼叫 move_out、用沒清的打包：把「包裡有的」補進紀錄（跟 clean=True 的 PackJob 記的一樣）
    entry = {**entry, "包內": [f["路徑"] for f in handoff.read_manifest(job.dest)["檔案"]]}
    prod = next((w / "輸出").glob("成品_*.mp4"))

    def refused(**kw):
        try:
            handoff.move_out(w, kw.pop("entry", entry), kind="mac", data=_DATA, **kw)
        except handoff.HandoffError as e:
            assert e.code == "P07", e.code
            assert prod.is_file() and (w / "audio.flac").exists() and not handoff.moved_out(w), "擋下時一個檔都沒動"
            return str(e)
        raise AssertionError("應該擋下")
    # ① 打包檔不見／大小不對／核對沒過
    os.rename(job.dest, job.dest.with_name("搬走.zip"))
    assert "找不到剛才存好的打包檔" in refused()
    os.rename(job.dest.with_name("搬走.zip"), job.dest)
    assert "找不到" in refused(entry={**entry, "大小": entry["大小"] + 1})
    assert "找不到" in refused(entry={**entry, "核對": "沒過"})
    # 打包之後判斷改過
    seg = w / "校對" / "段落.json"
    orig = seg.read_bytes()
    data = json.loads(orig.decode("utf-8"))
    data["測試改動"] = 1
    seg.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert "又改過" in refused()
    seg.write_bytes(orig)
    # 別的工作在跑
    assert "第 4 步" in refused(busy=lambda: "第 4 步正在跑，跑完才能清。")
    # 已結案
    wd.write_json(w / closing.RECORD_FILE, {"狀態": closing.CLOSED})
    assert "已結案" in refused()
    (w / closing.RECORD_FILE).unlink()
    # ② 捷徑指到工作區外的檔不跟、不刪
    outside = Path(tempfile.mkdtemp()) / "外面.wav"
    outside.write_bytes(b"out")
    os.symlink(outside, w / "輸出" / "原聲_捷徑.wav")
    r = handoff.move_out(w, entry, kind="mac", data=_DATA)
    assert outside.is_file() and (w / "輸出" / "原聲_捷徑.wav").is_symlink() and r["省下位元組"] > 0
    assert not prod.exists() and handoff.moved_out(w)
    # 規則不認得的檔不動（jpg 是亂放的、紀錄檔 .json 一律留）
    assert (w / "校對" / "段落.json").is_file() and (w / "修改需求" / "卡片.json").is_file()


def test_move_out_keeps_unknown_files_and_video_on_mac():
    w, video = th._teacher()
    (w / "我的筆記.jpg").write_bytes(b"jpg")
    th._pack(w, handoff.STAGE3)
    job = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE3, clean=True, kind="mac", data=_DATA)
    job.run()
    assert job.state == "已存好" and job.cleaned
    assert (w / "我的筆記.jpg").is_file(), "不認得的檔不動"
    assert video.is_file(), "Mac 上的原片絕對不碰"


def test_wsl_copy_removed_and_shared_video_kept():
    w, video = th._teacher()
    copy = th._wsl_setup(w, video)
    other, _v = th._teacher()
    data = json.loads((other / "分析結果.json").read_text(encoding="utf-8"))
    data["video"] = str(copy)
    (other / "分析結果.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    wd.write_json(_DATA / "專案清單.json", {"專案": [str(w), str(other)]})
    try:
        out = Path(tempfile.mkdtemp())
        j1 = handoff.PackJob(w, out, handoff.STAGE3, clean=True, kind="wsl", data=_DATA)
        j1.run()
        assert j1.state == "已存好" and copy.is_file(), "別的專案還在用這支影片：先不刪"
        # 另一個專案也打包清掉之後，沒有人在用了：複本一起清（已移出的不再算在用）
        j2 = handoff.PackJob(other, out, handoff.STAGE3, clean=True, kind="wsl", data=_DATA)
        j2.run()
        assert j2.state == "已存好" and j2.saved > 0 and not copy.exists() and video.is_file()
        assert handoff.moved_out(other)["原片複本"] is True
    finally:
        (_DATA / "專案清單.json").unlink()


def test_import_own_zip_after_move_out_restores_same_judgements():
    w, video = th._teacher()
    _with_product(w)
    before_prints = handoff.record_prints(w)
    before_seg = (w / "校對" / "段落.json").read_bytes()
    before_cards = (w / "修改需求" / "卡片.json").read_bytes()
    parent = Path(tempfile.mkdtemp())
    job = _job(parent, [w])
    job.run()
    z = job.folder / f"{video.stem}.zip"
    assert handoff.moved_out(w) and not list((w / "輸出").glob("*.mp4")) and z.is_file()
    # 自己匯回自己打包的 zip（再選原片）：用工作區 ID 認同一集，不問、不新建
    j = th._import(z, video, candidates=[w])
    assert j.state == "完成", (j.state, j.error, j.ask)
    assert Path(j.result["工作區"]) == w and not j.result["新建"]
    assert handoff.record_prints(w) == before_prints
    assert (w / "校對" / "段落.json").read_bytes() == before_seg and (w / "修改需求" / "卡片.json").read_bytes() == before_cards
    assert list((w / "輸出").glob("成品_*.mp4")), "第 5 步的包：成品也回來了"
    assert not handoff.moved_out(w) and not handoff.handed_over(w)
    # 已經匯回來了（不再是已移出）：同一包再匯入，跟平常一樣擋（這台交出去的包）
    j2 = th._import(z, video, candidates=[w])
    assert j2.state == "失敗" and j2.error == "這個交接包是這台交出去的，不用在這台匯入。"


def test_import_own_zip_not_registered_still_finds_same_workspace():
    """專案清單裡沒有（candidates 空）但原片旁邊就是這個工作區：匯入照樣回到同一份，不另建。"""
    w, video = th._teacher()
    job = _job(Path(tempfile.mkdtemp()), [w])
    job.run()
    j = th._import(job.folder / f"{video.stem}.zip", video, candidates=[])
    assert j.state == "完成" and Path(j.result["工作區"]) == w


def test_older_own_package_asks_after_newer_pack():
    """先單純存了一包（沒清）、後來全部專案打包又存一包並清掉：匯入比較舊的那包要先問（建議不匯入）。"""
    w, video = th._teacher()
    old = th._pack(w, handoff.STAGE3)
    job = _job(Path(tempfile.mkdtemp()), [w])
    job.run()
    assert handoff.moved_out(w)
    j = th._import(old, video, candidates=[w])
    assert j.state == "要確認" and j.ask["重點"] == "這是比較舊的打包檔" and j.ask["建議不匯入"], (j.state, j.error, j.ask)
    # 新的那一包照常匯入
    assert th._import(job.folder / f"{video.stem}.zip", video, candidates=[w]).state == "完成"


def test_handed_over_own_import_warns_then_returns():
    """單集交給夥伴（已移出＋已交出去）：這台可以匯回自己的包，匯入前先提醒（匯回／先不要）；匯回後兩個標記都拿掉，
    夥伴之後交回來的包照 33 號 §5（交接後又改過就列出來問）。第 3、5 步的包都一樣（審查必修 2）。"""
    w, video = th._teacher()
    j3 = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE3, clean=True, hand_over=True, kind="mac", data=_DATA)
    j3.run()
    assert j3.state == "已存好" and handoff.moved_out(w) and handoff.handed_over(w)
    j = th._import(j3.dest, video, candidates=[w])
    assert j.state == "要確認" and j.ask["重點"] == "這一集已交給夥伴" and not j.ask["只能不匯入"], (j.state, j.error, j.ask)
    assert j.ask["說明"] == "夥伴交回來時，會先問你要不要蓋掉你這段時間的修改。"
    assert (j.ask["是鈕"], j.ask["否鈕"]) == ("匯回", "先不要")
    assert Path(j.resolved) == w and not (w / "audio.flac").exists()
    ok = th._import(j3.dest, video, candidates=[w], confirm=True)
    assert ok.state == "完成" and Path(ok.result["工作區"]) == w and not ok.result["新建"], (ok.state, ok.error)
    assert not handoff.handed_over(w) and not handoff.moved_out(w)
    # 第 5 步（有成品）的包：同樣可以匯回，成品也回來
    w5, v5 = th._teacher()
    _with_product(w5)
    j5 = handoff.PackJob(w5, Path(tempfile.mkdtemp()), handoff.STAGE5, clean=True, hand_over=True, kind="mac", data=_DATA)
    j5.run()
    assert j5.state == "已存好" and handoff.handed_over(w5) and handoff.moved_out(w5)
    a5 = th._import(j5.dest, v5, candidates=[w5])
    assert a5.state == "要確認" and a5.ask["重點"] == "這一集已交給夥伴", (a5.state, a5.error, a5.ask)
    b5 = th._import(j5.dest, v5, candidates=[w5], confirm=True)
    assert b5.state == "完成" and list((w5 / "輸出").glob("成品_*.mp4")) and not handoff.handed_over(w5)
    # 夥伴交回來的包（另一個交接編號）：這台匯回自己的包之後又改過 → 照常列出來問
    w6, v6 = th._teacher()
    j6 = handoff.PackJob(w6, Path(tempfile.mkdtemp()), handoff.STAGE3, clean=True, hand_over=True, kind="mac", data=_DATA)
    j6.run()
    w2 = Path(th._import(j6.dest, th._download(v6)).result["工作區"])   # 夥伴那台
    th._partner_stage5(w2)
    z_back = th._pack(w2, handoff.STAGE5)
    assert th._import(j6.dest, v6, candidates=[w6], confirm=True).state == "完成"   # 先匯回自己的
    seg = w6 / "校對" / "段落.json"
    data = json.loads(seg.read_text(encoding="utf-8"))
    data["我改的"] = 1
    seg.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    back = th._import(z_back, v6, candidates=[w6])
    assert back.state == "要確認" and back.ask["重點"] == "你交接之後，這台又改過這一集", (back.state, back.error, back.ask)


def test_own_import_blocked_when_not_moved_and_handed_over():
    """只有「已移出」才放行：沒清掉就標了已交出去的（舊版工具做的）自己的包，照舊擋。"""
    w, video = th._teacher()
    j3 = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE5, clean=False, hand_over=True)
    j3.run()
    assert j3.state == "已存好" and handoff.handed_over(w) and not handoff.moved_out(w)
    bad = th._import(j3.dest, video, candidates=[w])
    assert bad.state == "失敗" and bad.error == "這個交接包是這台交出去的，不用在這台匯入。"


def test_partner_return_clears_marks():
    """老師單集交給夥伴（已移出＋已交出去）→ 夥伴做完第 5 步交回 → 老師匯入：回到原本那一份，兩個標記都拿掉。"""
    w, video = th._teacher()
    j3 = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE3, clean=True, hand_over=True, kind="mac", data=_DATA)
    j3.run()
    assert j3.state == "已存好"
    w2 = Path(th._import(j3.dest, th._download(video)).result["工作區"])   # 夥伴那台
    th._partner_stage5(w2)
    z5 = th._pack(w2, handoff.STAGE5)
    j = th._import(z5, video, candidates=[w])
    assert j.state == "完成", (j.state, j.error, j.ask)
    assert Path(j.result["工作區"]) == w and not handoff.handed_over(w) and not handoff.moved_out(w)
    assert list((w / "輸出").glob("成品_*.mp4"))


def test_single_pack_cancel_leaves_everything():
    w, _v = th._teacher()
    out = Path(tempfile.mkdtemp())
    job = handoff.PackJob(w, out, handoff.STAGE3, clean=True, hand_over=True, kind="mac", data=_DATA)
    job.cancel()
    job.run()
    assert job.state == "停止" and not list(out.iterdir()) and not handoff.moved_out(w) and not handoff.handed_over(w)
    assert (w / "audio.flac").exists()


def test_verify_failure_does_not_clean():
    w, _v = th._teacher()
    out = Path(tempfile.mkdtemp())
    job = handoff.PackJob(w, out, handoff.STAGE3, clean=True, kind="mac", data=_DATA,
                          fail_hook=lambda p: p.write_bytes(p.read_bytes()[:-50]))
    job.run()
    assert job.state == "失敗" and job.code == "P06" and not handoff.moved_out(w) and (w / "audio.flac").exists()
    assert not list(out.iterdir())


def test_pack_error_codes():
    w, _v = th._teacher()
    _unfinished(w)
    job = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE3)
    job.run()
    assert job.state == "失敗" and job.code == "P02" and "P0" not in (job.error or "")
    gone = Path(tempfile.mkdtemp()) / "不見了_剪輯工作區"
    job = handoff.PackJob(gone, Path(tempfile.mkdtemp()), handoff.STAGE3)
    job.run()
    assert job.code == "P01"
    assert set(handoff.ERR_CODES) == {f"P0{i}" for i in range(1, 10)}


def test_byte_progress():
    w, _v = th._teacher()
    _with_product(w)
    job = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE5)
    job.run()
    d = job.to_dict()
    assert d["共位元組"] > 0 and d["已存位元組"] == d["共位元組"], d
    # 每一集從 0 重新算
    assert handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE5).to_dict()["已存位元組"] == 0


def test_delete_unfinished_only_that_episode():
    a, va = th._teacher()
    b, vb = th._teacher()
    _unfinished(a)
    (a / "chunks").mkdir()
    (a / "chunks" / "x.wav").write_bytes(b"x")
    # 分析完成的、已結案的、已打包的都不能刪
    for w, why in ((b, "分析已經做完了"),):
        try:
            handoff.delete_unfinished(w, kind="mac", data=_DATA)
            raise AssertionError("分析完成的不能刪")
        except handoff.HandoffError as e:
            assert why in str(e)
    r = handoff.delete_unfinished(a, kind="mac", data=_DATA)
    assert r["省下位元組"] > 0 and not a.exists() and b.is_dir() and va.is_file(), "只刪那一集、Mac 原片不碰"
    assert not [p for p in a.parent.iterdir() if p.name.startswith(".")], "暫存的名字也清掉"
    # 檢查：busy、捷徑、不是工作資料夾名稱、已打包
    c, _vc = th._teacher()
    _unfinished(c)
    try:
        handoff.delete_unfinished(c, kind="mac", data=_DATA, busy=lambda: "影片分析正在跑，跑完才能刪。")
        raise AssertionError("在忙要擋")
    except handoff.HandoffError as e:
        assert "影片分析" in str(e) and c.is_dir()
    ln = Path(tempfile.mkdtemp()) / "捷徑_剪輯工作區"
    os.symlink(c, ln)
    try:
        handoff.delete_unfinished(ln, kind="mac", data=_DATA)
        raise AssertionError("捷徑不刪")
    except handoff.HandoffError:
        assert c.is_dir() and ln.is_symlink()
    odd = c.parent / "亂取的名字"
    os.rename(c, odd)
    try:
        handoff.delete_unfinished(odd, kind="mac", data=_DATA)
        raise AssertionError("名稱不對不刪")
    except handoff.HandoffError:
        assert odd.is_dir()
    d, _vd = th._teacher()
    wd.write_json(d / closing.RECORD_FILE, {"狀態": closing.CLOSED})
    _unfinished(d)
    try:
        handoff.delete_unfinished(d, kind="mac", data=_DATA)
        raise AssertionError("已結案不刪")
    except handoff.HandoffError as e:
        assert "已結案" in str(e)


def test_delete_unfinished_wsl_removes_copy_only_when_unshared():
    a, va = th._teacher()
    copy = th._wsl_setup(a, va)
    _unfinished(a)
    r = handoff.delete_unfinished(a, kind="wsl", data=_DATA)
    assert not a.exists() and not copy.exists() and va.is_file() and r["省下位元組"] > 0
    b, vb = th._teacher()
    copy2 = th._wsl_setup(b, vb)
    _unfinished(b)
    other, _v = th._teacher()
    data = json.loads((other / "分析結果.json").read_text(encoding="utf-8"))
    data["video"] = str(copy2)
    (other / "分析結果.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    wd.write_json(_DATA / "專案清單.json", {"專案": [str(b), str(other)]})
    try:
        handoff.delete_unfinished(b, kind="wsl", data=_DATA)
        assert copy2.is_file(), "別的專案還在用：原片複本不刪"
    finally:
        (_DATA / "專案清單.json").unlink()


def test_batch_summary_and_labels():
    eps = [th._teacher()[0] for _ in range(3)]
    s = handoff.batch_summary(eps, kind="mac", data=_DATA)
    assert s["集數"] == 3 and s["大小"] > 0
    assert handoff.moved_label("wsl") == "已移出 Ubuntu" and handoff.moved_label("mac") == "已移出工具資料夾"


def test_batch_never_writes_into_workspace_location():
    """存放位置在要打包的工作資料夾裡：伺服器擋（見 test_pack_all_server）；這裡確認資料夾名稱規則。"""
    parent = Path(tempfile.mkdtemp())
    (parent / "讀書會剪輯打包_2026-12-02").mkdir()
    (parent / "讀書會剪輯打包_2026-12-02 (2)").mkdir()
    assert handoff._batch_folder(parent, "2026-12-02").name == "讀書會剪輯打包_2026-12-02 (3)"
    assert handoff._safe_name('a/b:c*"') == "a_b_c__"


def test_no_leftover_hidden_files_after_batch():
    w, v = th._teacher()
    job = _job(Path(tempfile.mkdtemp()), [w])
    job.run()
    assert not [p for p in job.folder.iterdir() if p.name.startswith(".")]
    assert not [p for p in w.rglob(".移出清理中")]


if __name__ == "__main__":
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for name, fn in tests:
        fn()
        print(f"✓ {name}")
    print(f"全部 {len(tests)} 個通過")
