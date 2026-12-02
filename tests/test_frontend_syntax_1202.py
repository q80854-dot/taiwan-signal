"""2026-12-02：前端主程式語法檢查。字串測試抓不到語法錯誤（一個引號寫錯會讓整頁腳本停擺），
所以每次測試都用 Node 實際剖析 dashboard.html 內每一段 <script>。沒有安裝 Node 的環境略過。"""
import os
import re
import shutil
import subprocess
import tempfile

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="需要 Node.js")
def test_all_inline_scripts_parse():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    s = open(p, encoding="utf-8").read()
    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", s, re.S)
    assert scripts
    bad = []
    with tempfile.TemporaryDirectory() as d:
        for i, js in enumerate(scripts):
            if not js.strip():
                continue
            f = os.path.join(d, f"s{i}.js")
            open(f, "w", encoding="utf-8").write(js)
            r = subprocess.run(["node", "--check", f], capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                bad.append((i, r.stderr[:400]))
    assert not bad, bad
