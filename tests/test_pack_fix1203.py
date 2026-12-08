"""1202-1 修正輪（12/3–12/4）：快照打包＋對抗審查 r1–r7 的重現都不再重現。

全部是合成資料（tests/test_handoff.py 的假工作區），寫在系統暫存資料夾；不碰 ~/讀書會剪輯資料、不跑模型。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_pack_fix1203.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import test_handoff as th  # noqa: E402
import test_pack_all as tp  # noqa: E402
import test_pack_all_server as ts  # noqa: E402
from bookclub import closing, handoff  # noqa: E402
from bookclub import workdir as wd  # noqa: E402

_DATA = th._DATA
WEB = REPO_ROOT / "bookclub" / "web"
NODE = shutil.which("node")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _extras(w: Path) -> dict[str, Path]:
    """快照要看的幾個檔：標字版、舊版成品、沒被紀錄指到的嘗試聲音。"""
    out = w / "輸出"
    label = out / "成品_v1_標字版.mp4"
    label.write_bytes(os.urandom(30_000))
    old = out / "成品_v0_0-3_sw.mp4"
    old.write_bytes(os.urandom(20_000))
    return {"標字版": label, "舊版": old, "嘗試": w / "生成" / "老師" / "S001_第2次.wav"}


# ---------------------------------------------------------------------------
# 快照打包
# ---------------------------------------------------------------------------

def test_snapshot_step3_with_product_roundtrip():
    """有成品的集數在第 3 步打包：zip 含目前這一版成品、同版標字版、選定的生成聲音；舊版與沒選的聲音不在包裡；
    清掉之後匯回，在第 5 步看到同一版成品（位元組一致）。"""
    w, video = th._teacher()
    th._partner_stage5(w)
    ex = _extras(w)
    prod = w / "輸出" / "成品_v1_0-3_sw.mp4"
    voice = w / "生成" / "老師" / "S001_放回時間格.wav"
    sums = {p: _sha(p) for p in (prod, ex["標字版"], voice)}
    out = Path(tempfile.mkdtemp())
    job = handoff.PackJob(w, out, handoff.STAGE3, clean=True, hand_over=True, kind="mac", data=_DATA)
    job.run()
    assert job.state == "已存好", (job.state, job.error, job.detail)
    m = handoff.read_manifest(job.dest)
    inzip = {f["路徑"] for f in m["檔案"]}
    assert "輸出/成品_v1_0-3_sw.mp4" in inzip and "輸出/成品_v1_標字版.mp4" in inzip, inzip
    assert "生成/老師/S001_放回時間格.wav" in inzip
    assert "輸出/成品_v0_0-3_sw.mp4" not in inzip and "生成/老師/S001_第2次.wav" not in inzip
    assert m["哪一段"] == handoff.STAGE3 and m["有成品"] is True
    # 清掉：包裡有的（成品、標字版、選定聲音）與打包時就在的舊版成品清掉；沒帶的嘗試聲音不能刪
    assert not prod.exists() and not ex["標字版"].exists() and not voice.exists() and not ex["舊版"].exists()
    assert ex["嘗試"].is_file(), "包裡沒帶的生成聲音不能刪"
    assert handoff.moved_out(w) and handoff.handed_over(w)
    # 匯回（單集打包後這台可以匯回自己的包）→ 同一版成品回來、打開第 5 步
    ask = th._import(job.dest, video, candidates=[w])
    assert ask.state == "要確認" and ask.ask["重點"] == "這一集已交給夥伴"
    back = th._import(job.dest, video, candidates=[w], confirm=True)
    assert back.state == "完成", (back.state, back.error)
    assert back.result["去哪一步"] == "step5"
    assert _sha(prod) == sums[prod] and _sha(ex["標字版"]) == sums[ex["標字版"]] and _sha(voice) == sums[voice]


def test_snapshot_without_product_stays_small_and_opens_step3():
    w, video = th._teacher()
    out = Path(tempfile.mkdtemp())
    job = handoff.PackJob(w, out, handoff.STAGE3, clean=True, hand_over=False, kind="mac", data=_DATA)
    job.run()
    assert job.state == "已存好" and job.size < 5_000_000
    m = handoff.read_manifest(job.dest)
    assert m["有成品"] is False and not [f for f in m["檔案"] if f["路徑"].startswith("輸出/") and f["路徑"].endswith(".mp4")]
    back = th._import(job.dest, video, candidates=[w])
    assert back.state == "完成" and back.result["去哪一步"] == "step3"


def test_snapshot_step5_and_batch_use_the_same_content():
    """第 5 步、全部專案打包、第 3 步：同一集包出來的檔案清單一樣（只差「在哪一步按的」）。"""
    w, _v = th._teacher()
    th._partner_stage5(w)
    _extras(w)
    names = {}
    for tag, stage in (("3", handoff.STAGE3), ("5", handoff.STAGE5)):
        pj = handoff.PackJob(w, Path(tempfile.mkdtemp()), stage, hand_over=False)   # 不標已交出去（不然整批會跳過這集）
        pj.run()
        assert pj.state == "已存好", pj.error
        names[tag] = {f["路徑"] for f in handoff.read_manifest(pj.dest)["檔案"]}
    job = tp._job(Path(tempfile.mkdtemp()), [w])
    job.run()
    zb = job.folder / f"{closing.video_stem(w)}.zip"
    names["批"] = {f["路徑"] for f in handoff.read_manifest(zb)["檔案"]}
    assert names["3"] == names["5"] == names["批"]


def test_old_style_packages_still_import():
    """舊版工具做的包（交接清單沒有「有成品」欄）照樣匯入：第 5 步包去第 5 步、第 3 步包照舊去第 4 步。"""
    for stage, want in ((handoff.STAGE5, "step5"), (handoff.STAGE3, "step4")):
        w, video = th._teacher()
        if stage == handoff.STAGE5:
            th._partner_stage5(w)
        z = th._pack(w, stage)
        old = z.with_name("舊版_" + z.name)
        with zipfile.ZipFile(z) as zin, zipfile.ZipFile(old, "w") as zout:
            for it in zin.infolist():
                data = zin.read(it.filename)
                if it.filename == handoff.LIST_NAME:
                    mm = json.loads(data.decode("utf-8"))
                    mm.pop("有成品")
                    data = json.dumps(mm, ensure_ascii=False).encode("utf-8")
                zout.writestr(it, data)
        j = th._import(old, th._download(video))
        assert j.state == "完成", (j.state, j.error)
        assert j.result["去哪一步"] == want


def test_move_out_only_deletes_what_the_pack_has():
    """清的時候只動包裡有的、或打包時就在的舊版成品；打包之後才出現的成品（新的一版）不能刪。"""
    w, _v = th._teacher()
    th._partner_stage5(w)
    job = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE5, clean=False, hand_over=False)
    job.run()
    entry = handoff.last_export(w)
    entry = {**entry, "包內": [f["路徑"] for f in handoff.read_manifest(job.dest)["檔案"] if f["路徑"].endswith((".mp4", ".wav"))],
             "舊版成品": []}
    newer = w / "輸出" / "成品_v2_0-3_sw.mp4"
    newer.write_bytes(b"new")
    (w / "生成" / "_嘗試快取.json").write_text("{}", encoding="utf-8")
    handoff.move_out(w, entry, kind="mac", data=_DATA)
    assert newer.is_file(), "打包之後才出現的成品不能刪"
    assert not (w / "輸出" / "成品_v1_0-3_sw.mp4").exists() and not (w / "生成" / "_嘗試快取.json").exists()


# ---------------------------------------------------------------------------
# r1–r7
# ---------------------------------------------------------------------------

def test_r1_stage3_with_product_keeps_everything_that_is_not_packed():
    """r1：第 3 步打包有成品的集數：成品不再憑空消失（在包裡，或沒帶就留著）。"""
    w, _v = th._teacher()
    th._partner_stage5(w)
    job = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE3, clean=True, hand_over=True, kind="mac", data=_DATA)
    job.run()
    m = handoff.read_manifest(job.dest)
    assert any(f["路徑"].endswith("成品_v1_0-3_sw.mp4") for f in m["檔案"])
    assert any(f["路徑"].endswith("S001_放回時間格.wav") for f in m["檔案"])


def test_r2_crash_mid_move_out_does_not_lose_product():
    """r2：清到一半當機（成品已搬進 .移出清理中/、還沒記已移出）→ 再按全部專案打包：先放回去，新包帶得到成品。"""
    w, _v = th._teacher()
    th._partner_stage5(w)
    prod = next((w / "輸出").glob("成品_*.mp4"))
    digest = _sha(prod)
    j = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE5, clean=False, hand_over=False)
    j.run()
    assert j.state == "已存好"
    tmp = w / handoff.MOVE_DIR / "輸出"
    tmp.mkdir(parents=True)
    os.rename(prod, tmp / prod.name)
    assert not handoff.moved_out(w)
    plan = handoff.batch_plan([w])[0]
    assert plan["大小"] >= (tmp / prod.name).stat().st_size, "上次沒清完的檔也算進預估大小"
    job = tp._job(Path(tempfile.mkdtemp()), [w])
    job.run()
    assert job.state == "已完成" and job.tally()["存好"], job.tally()
    m = handoff.read_manifest(job.folder / f"{closing.video_stem(w)}.zip")
    pf = next(f for f in m["檔案"] if f["路徑"].endswith(".mp4"))
    assert pf["sha256"] == digest, "新的包帶到了成品"
    assert not (w / handoff.MOVE_DIR).exists() and not list(w.rglob("成品_*.mp4"))
    # 放不回去（原位已經有別的檔）：不刪、不蓋，P09
    w2, _v2 = th._teacher()
    (w2 / handoff.MOVE_DIR / "輸出").mkdir(parents=True)
    (w2 / handoff.MOVE_DIR / "輸出" / "成品_x.mp4").write_bytes(b"a")
    (w2 / "輸出").mkdir(exist_ok=True)
    (w2 / "輸出" / "成品_x.mp4").write_bytes(b"b")
    try:
        handoff.restore_move_tmp(w2)
        raise AssertionError("應該停下來")
    except handoff.HandoffError as e:
        assert e.code == "P09"
    assert (w2 / handoff.MOVE_DIR / "輸出" / "成品_x.mp4").read_bytes() == b"a" and (w2 / "輸出" / "成品_x.mp4").read_bytes() == b"b"


def test_r3_relay_and_own_import():
    """r3：單集第 5 步打包後可以匯回自己的包（提醒後匯回）；夥伴那邊也一樣；匯回後兩個標記拿掉。"""
    w, video = th._teacher()
    th._partner_stage5(w)
    j = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE5, clean=True, hand_over=True, kind="mac", data=_DATA)
    j.run()
    assert j.state == "已存好"
    a = th._import(j.dest, video, candidates=[w])
    assert a.state == "要確認" and a.ask["重點"] == "這一集已交給夥伴" and a.ask["是鈕"] == "匯回" and a.ask["否鈕"] == "先不要"
    b = th._import(j.dest, video, candidates=[w], confirm=True)
    assert b.state == "完成" and not handoff.handed_over(w) and not handoff.moved_out(w)
    # 夥伴那台自己打包第 5 步（已移出＋已交出去）也能匯回自己的
    w3, v3 = th._teacher()
    j3 = handoff.PackJob(w3, Path(tempfile.mkdtemp()), handoff.STAGE3, clean=True, hand_over=True, kind="mac", data=_DATA)
    j3.run()
    w2 = Path(th._import(j3.dest, th._download(v3)).result["工作區"])
    th._partner_stage5(w2)
    j5 = handoff.PackJob(w2, Path(tempfile.mkdtemp()), handoff.STAGE5, clean=True, hand_over=True, kind="mac", data=_DATA)
    j5.run()
    assert j5.state == "已存好"
    again = th._import(j5.dest, v3, candidates=[w2], confirm=True)
    assert again.state == "完成", (again.state, again.error)


def test_r3_ui_no_switch_for_moved_rows():
    """r3：已移出的列（不管有沒有交給夥伴）沒有「切換」。"""
    if not NODE:
        return
    src = (WEB / "handoff.js").read_text(encoding="utf-8")
    m = re.search(r"^function hoRowOnlyRecords\(.*?^\}\n", src, re.S | re.M)
    code = m.group(0) + """
console.log(JSON.stringify([hoRowOnlyRecords({"交接": {"已移出": {"位置顯示": "D:\\\\a"}, "已交出去": "2026-12-02"}}),
  hoRowOnlyRecords({"交接": {"已移出": {"位置顯示": "D:\\\\a"}}}), hoRowOnlyRecords({"交接": {"已交出去": "2026-12-02"}}), hoRowOnlyRecords({})]));"""
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30)
    assert json.loads(out.stdout.strip()) == [True, True, False, False], out.stdout + out.stderr


def test_r5a_delete_unfinished_never_deletes_original_inside_workdir():
    """r5(a)：原片放在這一集工作資料夾裡面（Mac）→ 不能刪，原片還在。"""
    w, _v = th._teacher()
    (w / "校對" / "段落.json").unlink()
    inner = w / "下載" / "讀書會第二十堂.mp4"
    inner.parent.mkdir()
    inner.write_bytes(os.urandom(50_000))
    d = json.loads((w / "分析結果.json").read_text(encoding="utf-8"))
    d["video"] = str(inner)
    (w / "分析結果.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    for fn in (lambda: handoff.unfinished_check(w, kind="mac", data=_DATA),
               lambda: handoff.delete_unfinished(w, kind="mac", data=_DATA)):
        try:
            fn()
            raise AssertionError("應該擋下")
        except handoff.HandoffError as e:
            assert "原片放在這一集的工作資料夾裡" in str(e)
    assert inner.is_file() and w.is_dir()
    assert handoff.unfinished_info(w, kind="mac", data=_DATA) == (False, 0)


def test_r5b_wsl_early_stop_removes_the_copied_video():
    """r5(b)：WSL 上分析很早就停（還沒有分析結果.json）→ 刪掉這集也刪 Ubuntu 裡工具複製進來的原片複本；別的專案共用就不刪。"""
    vdir = _DATA / "影片"
    vdir.mkdir(parents=True, exist_ok=True)

    def make(name: str):
        w, _v = th._teacher()
        nw = vdir / f"{name}_剪輯工作區"
        shutil.move(str(w), str(nw))
        cp = vdir / f"{name}.mp4"
        cp.write_bytes(os.urandom(70_000))
        (nw / "校對" / "段落.json").unlink()
        (nw / "分析結果.json").unlink()
        for p in (nw / "transcript").glob("*.json"):
            p.unlink()
        return nw, cp
    w, cp = make("早停第一堂")
    row = handoff.unfinished_check(w, kind="wsl", data=_DATA)
    assert row and Path(row["路徑"]) == cp
    assert handoff.unfinished_size(w, kind="wsl", data=_DATA) >= cp.stat().st_size
    r = handoff.delete_unfinished(w, kind="wsl", data=_DATA)
    assert not cp.exists() and not w.exists() and r["省下位元組"] >= 70_000
    # Mac：只刪工作資料夾，原片是原檔不碰
    w2, cp2 = make("早停第二堂")
    handoff.delete_unfinished(w2, kind="mac", data=_DATA)
    assert cp2.is_file() and not w2.exists()


def test_r4_busy_copy_blocks_batch_start_and_close_pack_is_blocked_during_batch():
    """r4：有複製工作在跑時全部專案打包開始前就擋（一句白話，不是每集 P07）；整批在跑時結案打包也擋。"""
    eps = ts._setup()
    loc = Path(tempfile.mkdtemp())
    httpd, base = ts._serve(eps["成品"])
    try:
        httpd.copy_jobs["假的"] = types.SimpleNamespace(running=True, purpose="影片")
        code, r = ts._call(base, "/api/batch/start", {"路徑": str(loc), "集": [str(eps["成品"]), str(eps["紀錄"])]})
        assert code == 400 and "正在複製檔案" in r["error"] and "打包" in r["error"], (code, r)
        assert not list(loc.iterdir()), "一個檔都沒開始存"
        plan = ts._call(base, "/api/batch/plan")[1]
        assert plan["忙碌"] and "複製" in plan["忙碌"]
        code, r = ts._call(base, "/api/handoff/pack", {"段": "第3步", "路徑": str(loc)})
        assert code == 400 and "正在複製檔案" in r["error"]
        del httpd.copy_jobs["假的"]
        httpd.batch_job = types.SimpleNamespace(running=True, state="打包中")
        why = httpd._close_busy()
        assert why and "全部專案打包" in why and "結案打包" in why
        httpd.batch_job = None
        assert httpd._close_busy() is None
    finally:
        httpd.batch_job = None
        httpd.shutdown()
        httpd.server_close()


def test_r6_web_system_kind_after_refresh():
    """r6(b)：重新整理之後 bpPlan 是 null，完成視窗仍用伺服器給的系統別（WSL 寫「Ubuntu 裡」）。"""
    eps = ts._setup()
    httpd, base = ts._serve(eps["成品"])
    try:
        st = ts._call(base, "/api/batch/state")[1]
        assert st["系統"] in ("mac", "wsl", "linux")
    finally:
        httpd.shutdown()
        httpd.server_close()
    if not NODE:
        return
    src = (WEB / "batch.js").read_text(encoding="utf-8")
    m = re.search(r"^(async )?function bpFinish\(.*?^\}\n", src, re.S | re.M)
    code = ("let bpPlan=null, bpLast=null; async function uiAlert(){}; function bpDone(){}; function render(){};\n"
            "async function apiGet(){ return {\"系統\": \"wsl\"}; }\n" + m.group(0) + """
bpFinish({"狀態": "已完成", "結果": {"存好": [], "沒存好": [], "沒打包": []}}).then(() => console.log(JSON.stringify({kind: bpLast.kind})));""")
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30)
    assert json.loads(out.stdout.strip()) == {"kind": "wsl"}, out.stdout + out.stderr


def test_r7_legacy_unfinished_has_no_delete_button():
    """r7：舊位置 `工作區/<名稱>` 分析沒做完：完成視窗與總覽都不給「刪掉這集」。"""
    w, _v = th._teacher()
    legacy = w.parent / "工作區" / "舊的一集"
    legacy.parent.mkdir()
    os.rename(w, legacy)
    (legacy / "校對" / "段落.json").unlink()
    ep = handoff.episode_plan(legacy)
    assert ep["略過碼"] == "未分析完"
    assert handoff.unfinished_info(legacy, kind="mac", data=_DATA) == (False, 0)
    job = tp._job(Path(tempfile.mkdtemp()), [legacy])
    job.run()
    assert job.skipped and job.skipped[0]["可刪"] is False
    assert job.to_dict()["跳過"] == 1
    # 一般位置的才給
    w2, _v2 = th._teacher()
    (w2 / "校對" / "段落.json").unlink()
    can, size = handoff.unfinished_info(w2, kind="mac", data=_DATA)
    assert can and size > 0


def test_progress_shows_done_of_total_and_stop_confirm_is_bold():
    # 12/8 宇軒：進度改寫「已完成 N／共 N 集。」換行再寫存到哪裡，不寫「跳過 N 集」（跟停止視窗的數字對不起來）
    bp = (WEB / "batch.js").read_text(encoding="utf-8")
    assert '已完成 ${job["這次已完成"]}／${job["共幾集"]} 集。\\n存到' in bp and "集、跳過" not in bp
    assert 'p1.style.fontWeight = "700"' in bp
    assert "boldFirst" in (WEB / "ui.js").read_text(encoding="utf-8")


def test_single_pack_error_popup_only_when_unexpected():
    """小 3：單集打包失敗，自己能改正的錯誤紅字留在原處（不跳截圖視窗）；P07 標題寫「存好了，但這台還沒清掉」。"""
    src = (WEB / "handoff.js").read_text(encoding="utf-8")
    assert 'job["狀態"] === "失敗" && job["意外"]' in src and '(job["意外"] || job["代碼"])' not in src
    assert "交接包存好了，但這台還沒清掉" in src and "存好了，還沒清掉" in src
    # 後端：P03（檔案變了）、P07（打包後又改過）不是意外
    w, _v = th._teacher()
    j = handoff.PackJob(w, Path(tempfile.mkdtemp()), handoff.STAGE3, clean=True, hand_over=True, kind="mac", data=_DATA,
                        busy=lambda: "第 4 步正在跑，跑完才能清。")
    j.run()
    assert j.state == "失敗" and j.code == "P07" and j.unexpected is False and handoff.handed_over(w)


if __name__ == "__main__":
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for name, fn in tests:
        fn()
        print(f"✓ {name}")
    print(f"全部 {len(tests)} 個通過")
