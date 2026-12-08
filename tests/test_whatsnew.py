"""左下角版本按鈕（#336）：whatsnew.js 的版本號要跟程式版本一致，發版時才不會忘了改重點。
獨立可跑：PYTHONPATH=. .venv/bin/python tests/test_whatsnew.py
"""

from __future__ import annotations

import _testtmp  # noqa: F401

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bookclub  # noqa: E402

web = ROOT / "bookclub" / "web"
js = (web / "whatsnew.js").read_text(encoding="utf-8")
assert re.search(r'"版本": "([^"]+)"', js).group(1) == bookclub.__version__, "發版時 whatsnew.js 要跟版本號一起改"
assert 'src="whatsnew.js"' in (web / "index.html").read_text(encoding="utf-8")
assert "verBtn" in (web / "app.js").read_text(encoding="utf-8")
print("OK 1 個測試通過")
