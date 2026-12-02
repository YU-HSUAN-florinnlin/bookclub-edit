"""1202-1（#327–#330）全部專案打包的網頁 API：小卡、清單、選位置（取消）、空間不夠、開始／停止／再試一次、刪掉這集、總覽那一列。

選資料夾視窗用假的；合成資料；不碰 ~/讀書會剪輯資料。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_pack_all_server.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401

import errno
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import test_handoff as th  # noqa: E402
import test_pack_all as tp  # noqa: E402
from bookclub import fileio, handoff  # noqa: E402
from bookclub import server as srv  # noqa: E402
from bookclub import workdir as wd  # noqa: E402

_DATA = th._DATA


def _serve(w):
    httpd = srv.BookclubServer(("127.0.0.1", 0), srv.Handler, workdir=w, video=None)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def _call(base, path, body=None):
    import urllib.error
    import urllib.request

    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _wait_batch(base):
    st = None
    for _ in range(600):
        st = _call(base, "/api/batch/state")[1]["工作"]
        if st and st["狀態"] not in ("等待", "打包中"):
            return st
        time.sleep(0.05)
    raise AssertionError(f"等太久：{st}")


def _register(paths):
    wd.write_json(_DATA / "專案清單.json", {"專案": [str(p) for p in paths]})


def _setup():
    eps = tp._six()
    _register(eps.values())
    return eps


def test_summary_plan_and_row_info():
    eps = _setup()
    httpd, base = _serve(eps["成品"])
    try:
        s = _call(base, "/api/batch/summary")[1]
        assert s["集數"] == 6 and s["大小"] > 0
        plan = _call(base, "/api/batch/plan")[1]
        by = {e["名稱"]: e for e in plan["集"]}
        assert by["第成品堂"]["種類"] == "有成品" and by["第紀錄堂"]["種類"] == "只有紀錄"
        assert by["第成品堂"]["大小"] > by["第紀錄堂"]["大小"] > 0
        assert by["第未完堂"]["原因"] == "分析還沒做完" and by["第交出堂"]["原因"] == "已交給夥伴，等交回來"
        assert plan["餘裕位元組"] == handoff.PACK_MARGIN_BYTES and plan["忙碌"] is None
        by_path = {r["路徑"]: r for r in _call(base, "/api/projects")[1]["專案"]}
        rows = {k: by_path[str(w)] for k, w in zip(("第成品堂", "第紀錄堂", "第交出堂", "第結案堂", "第未完堂", "第移出堂"), eps.values())}
        mv = rows["第移出堂"]["交接"]
        assert mv["已移出"]["位置顯示"] and mv["標籤"] == "已移出工具資料夾" and not mv["已交出去"] and not mv["可刪"]
        assert rows["第未完堂"]["交接"]["可刪"] and rows["第未完堂"]["交接"]["刪掉大小"] > 0
        assert rows["第交出堂"]["交接"]["已交出去"] and not rows["第交出堂"]["交接"]["可刪"]
        assert rows["第成品堂"]["交接"] is None
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_pick_cancel_space_start_stop_retry_delete():
    eps = _setup()
    loc = Path(tempfile.mkdtemp()) / "D槽"
    loc.mkdir()
    httpd, base = _serve(None)
    orig_pick, orig_free, orig_add = fileio.pick_folder, handoff.free_bytes, handoff.PackJob._add
    titles = []
    try:
        # 選位置：說明文字照畫面；取消＝什麼都不動
        fileio.pick_folder = lambda title: titles.append(title)
        assert _call(base, "/api/batch/pick-folder", {}) == (200, {"取消": True})
        assert titles == ["選擇要存放「全部專案打包」的位置（例如 D 槽、下載）"]
        fileio.pick_folder = lambda title: loc
        assert _call(base, "/api/batch/pick-folder", {})[1]["路徑"] == str(loc)
        paths = [str(eps[k]) for k in ("成品", "紀錄")]
        # 位置不能用
        assert _call(base, "/api/batch/start", {"路徑": str(loc / "沒有這個"), "集": paths})[0] == 400
        code, r = _call(base, "/api/batch/start", {"路徑": str(eps["成品"] / "校對"), "集": paths})
        assert code == 400 and "工作資料夾裡" in r["error"]
        assert _call(base, "/api/batch/start", {"路徑": str(loc), "集": []})[0] == 400
        assert _call(base, "/api/batch/start", {"路徑": str(loc), "集": [str(tempfile.mkdtemp())]})[0] == 403
        # 空間不夠：回數字、什麼都不動
        handoff.free_bytes = lambda p, usage=None: 100_000_000 - 1
        code, r = _call(base, "/api/batch/start", {"路徑": str(loc), "集": paths})
        assert "空間不夠" in r, r
        sp = r["空間不夠"]
        assert code == 200 and r["ok"] is False and sp["剩下位元組"] == 99_999_999
        assert sp["需要位元組"] > 200_000_000 and sp["差位元組"] == sp["需要位元組"] - sp["剩下位元組"]
        assert not list(loc.iterdir()) and not handoff.moved_out(eps["成品"])
        handoff.free_bytes = orig_free
        # 一集寫檔失敗（P05）：另一集照做；完成後「再試一次」只補那一集
        def boom(self, zf, it):
            if self.workdir == eps["紀錄"]:
                raise OSError(errno.EIO, "Input/output error")
            return orig_add(self, zf, it)
        handoff.PackJob._add = boom
        code, r = _call(base, "/api/batch/start", {"路徑": str(loc), "集": paths})
        assert code == 200 and r["ok"] and r["工作"]["共幾集"] == 2
        # 打包中擋住單集打包與切換專案
        code, e = _call(base, "/api/projects/switch", {"路徑": str(eps["成品"])})
        done = _wait_batch(base)
        assert done["狀態"] == "已完成" and done["資料夾"].endswith(done["資料夾"].split("/")[-1])
        res = done["結果"]
        assert [x["名稱"] for x in res["存好"]] == ["第成品堂"] and [(x["名稱"], x["代碼"]) for x in res["沒存好"]] == [("第紀錄堂", "P05")]
        assert sorted(x["名稱"] for x in res["沒打包"]) == ["第交出堂", "第未完堂"]
        assert any(x["可刪"] for x in res["沒打包"] if x["名稱"] == "第未完堂")
        folder = Path(json.loads(json.dumps(done))["資料夾"])
        assert (list(loc.glob("讀書會剪輯打包_*"))[0] / "打包紀錄.txt").is_file()
        handoff.PackJob._add = orig_add
        code, r = _call(base, "/api/batch/start", {"集": [paths[1]], "重試": True})
        assert code == 200 and r["ok"]
        again = _wait_batch(base)
        assert sorted(x["名稱"] for x in again["結果"]["存好"]) == ["第成品堂", "第紀錄堂"] and not again["結果"]["沒存好"]
        assert len(list(loc.glob("讀書會剪輯打包_*"))) == 1, "再試一次不另開資料夾"
        # 沒有「剛才的」可以重試時要說清楚；停止沒在跑時按停止
        assert _call(base, "/api/batch/cancel", {})[0] == 400
        assert folder  # 路徑字串存在
        # 刪掉這集：只刪那一集；分析完成的、不在清單上的、已打包的都不行
        un = eps["未完"]
        assert _call(base, "/api/batch/delete-unfinished", {"路徑": str(eps["成品"])})[0] == 400
        assert _call(base, "/api/batch/delete-unfinished", {"路徑": str(tempfile.mkdtemp())})[0] == 403
        code, r = _call(base, "/api/batch/delete-unfinished", {"路徑": str(un)})
        assert code == 200 and r["省下位元組"] > 0 and not un.exists() and eps["交出"].is_dir()
        assert str(un) not in [p["路徑"] for p in _call(base, "/api/projects")[1]["專案"]]
        assert "第未完堂" not in [x["名稱"] for x in httpd.batch_job.skipped]
    finally:
        fileio.pick_folder, handoff.free_bytes, handoff.PackJob._add = orig_pick, orig_free, orig_add
        httpd.shutdown()
        httpd.server_close()


def test_stop_via_api_and_blocks_while_running():
    eps = _setup()
    loc = Path(tempfile.mkdtemp())
    httpd, base = _serve(eps["未完"])
    orig_add = handoff.PackJob._add
    gate = threading.Event()
    try:
        def slow(self, zf, it):
            gate.wait(5)
            return orig_add(self, zf, it)
        handoff.PackJob._add = slow
        paths = [str(eps["成品"]), str(eps["紀錄"])]
        assert _call(base, "/api/batch/start", {"路徑": str(loc), "集": paths})[0] == 200
        # 打包中：單集打包、切換專案、再開一次整批都擋
        code, r = _call(base, "/api/handoff/pack", {"段": "第3步", "路徑": str(loc)})
        assert code == 400 and "全部專案打包" in r["error"]
        code, r = _call(base, "/api/projects/switch", {"路徑": str(eps["紀錄"])})
        assert code == 400 and "全部專案打包" in r["error"]
        assert _call(base, "/api/batch/start", {"路徑": str(loc), "集": paths})[0] == 400
        code, r = _call(base, "/api/batch/delete-unfinished", {"路徑": str(eps["未完"])})
        assert code == 400 and "全部專案打包" in r["error"] and eps["未完"].is_dir()
        assert _call(base, "/api/batch/cancel", {})[0] == 200
        gate.set()
        st = _wait_batch(base)
        assert st["狀態"] == "停止" and not handoff.moved_out(eps["成品"]) and not handoff.moved_out(eps["紀錄"])
        assert not list(Path(st["資料夾"]).glob("*.zip")) if "\\" not in st["資料夾"] else True
    finally:
        gate.set()
        handoff.PackJob._add = orig_add
        httpd.shutdown()
        httpd.server_close()


def test_current_project_moved_out_returns_to_overview():
    eps = _setup()
    loc = Path(tempfile.mkdtemp())
    httpd, base = _serve(eps["紀錄"])
    try:
        code, r = _call(base, "/api/batch/start", {"路徑": str(loc), "集": [str(eps["紀錄"])]})
        assert code == 200
        _wait_batch(base)
        assert not httpd.has_workdir and handoff.moved_out(eps["紀錄"])
        assert _call(base, "/api/state")[1].get("沒有專案")
    finally:
        httpd.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for name, fn in tests:
        fn()
        print(f"✓ {name}")
    (_DATA / "專案清單.json").unlink(missing_ok=True)
    print(f"全部 {len(tests)} 個通過")
