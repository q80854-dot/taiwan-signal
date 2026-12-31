"""公開程式庫的內容檢查（2026-12-31 站主要求）：金鑰由 gitleaks 擋，這裡擋它不會報的東西。"""
import os
import re
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTACT = "taiwansignal"          # 對外公開的聯絡信箱（隱私說明一定要寫）
# 內部審查與規劃不放公開程式庫；要留就放私有的地方
PRIVATE = ("docs/research/codex/", "docs/unified/", "docs/reviews/", "docs/ops/SECURITY_TRADING_PLAN")
SKIP = (".png", ".jpg", ".jpeg", ".webp", ".woff", ".woff2", ".ico", ".gz", ".zip", ".pdf")


def _files():
    r = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True)
    if r.returncode or not r.stdout:
        pytest.skip("不是 git 工作目錄")
    return [f for f in r.stdout.split("\0") if f and os.path.isfile(os.path.join(ROOT, f))]


def _text(f):
    with open(os.path.join(ROOT, f), encoding="utf-8", errors="ignore") as h:
        return h.read()


def test_nothing_private_in_the_public_repo():
    files, bad = _files(), []
    mail = re.compile(r"([A-Za-z0-9._%+\-]+)@(?:gmail|hotmail|yahoo|outlook|icloud)\.[a-z]{2,}", re.I)
    res = re.compile(r"\b(?:srv|dpg|tea|red|crn)-[a-z0-9]{18,}\b")          # 主機平台的資源編號
    idno = re.compile(r"(?<![A-Za-z0-9])[A-Z][12]\d{8}(?![0-9A-Za-z])")
    for f in files:
        if f.startswith(PRIVATE):
            bad.append(f"{f}：內部文件")
        if f.lower().endswith(SKIP) or f == "templates/dashboard.html":
            continue
        t = _text(f)
        bad += [f"{f}：個人信箱" for m in mail.finditer(t) if CONTACT not in m.group(1).lower().replace(".", "")]
        bad += [f"{f}：主機資源編號" for _ in res.finditer(t)]
        if not f.startswith("tests/"):
            bad += [f"{f}：像身分證字號" for _ in idno.finditer(t)]
    assert not bad, bad[:20]


def test_every_setting_is_documented():
    """程式讀的每個環境變數，都要在 .env.example 或 docs/ops 查得到。"""
    files = _files()
    pat = re.compile(r"""(?:environ\.get|environ\[|getenv|\b_env(?:_int|_on)?)\(?\s*["']([A-Z][A-Z0-9_]{3,})["']""")
    used = {}
    for f in files:
        if f.endswith(".py") and not f.startswith(("tests/", "research/", "scripts/", "docs/", "agents/")):
            for m in pat.finditer(_text(f)):
                used.setdefault(m.group(1), f)
    docs = _text(".env.example") + "".join(_text(f) for f in files if f.startswith("docs/ops/"))
    known = set(re.findall(r"[A-Z][A-Z0-9_]{3,}", docs))
    # FUBON_*：網站不可持有券商憑證，刻意不寫進說明；SERVER_PROTOCOL 是網頁伺服器給的，不是設定
    skip = ("FUBON_", "TRADING_", "SERVER_PROTOCOL")
    miss = {k: v for k, v in used.items() if k not in known and not k.startswith(skip)}
    assert not miss, miss
