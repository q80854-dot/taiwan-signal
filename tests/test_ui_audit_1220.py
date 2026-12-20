"""2026-12-20 外部工程審查（介面與 CI）：U01、U02、U03 前半、U05 的靜態與流程檢查。
瀏覽器行為（試算器、掃描卡五種狀態、回測頁鍵盤操作）在 tests/test_ui_audit_1220_browser.py。"""
import os
import re
import subprocess
import sys

from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _wf():
    with open(os.path.join(ROOT, ".github", "workflows", "tests.yml"), encoding="utf-8") as f:
        return f.read()


def _jobs(wf):
    """把 workflow 依 jobs 底下第一層（兩格縮排）切成 {job 名稱: 內容}；不依賴 PyYAML（CI 沒裝）。"""
    body = wf[wf.index("\njobs:"):]
    parts = re.split(r"\n  ([A-Za-z0-9_-]+):\n", body)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


# ---------------- U05：CI 要看得出瀏覽器測試有沒有真的執行 ----------------

def test_u05_pytest_job_prints_skip_summary():
    jobs = _jobs(_wf())
    runs = re.findall(r"run: (python -m pytest[^\n]*)", jobs["pytest"])
    assert runs and all(" -ra" in r for r in runs), runs      # 每次都印出跳過原因摘要


def test_u05_separate_browser_job_requires_browser():
    jobs = _jobs(_wf())
    bj = [v for v in jobs.values() if "playwright install" in v]
    assert len(bj) == 1, "需要一個獨立的瀏覽器測試工作"
    j = bj[0]
    assert "--with-deps chromium" in j
    assert re.search(r"playwright@\d+\.\d+\.\d+", j), "playwright 要釘版本"
    assert "REQUIRE_BROWSER: '1'" in j                         # 必要瀏覽器測試找不到瀏覽器時失敗，不是略過
    assert "tests/test_landing_browser.py" in j and " -ra" in j
    # 第三方 Action 一律釘完整 commit SHA（F-16）
    for u in re.findall(r"uses: ([^\s]+)", j):
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u), u


def _run_landing_without_browser(extra_env):
    env = dict(os.environ)
    env.pop("REQUIRE_BROWSER", None)
    env.update(extra_env)
    env["PATH"] = os.path.join(ROOT, "no-such-bin")             # 找不到 node＝沒有瀏覽器
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-ra", "-p", "no:cacheprovider",
                           "tests/test_landing_browser.py"],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)


def test_u05_missing_browser_is_skip_by_default_but_fail_when_required():
    r = _run_landing_without_browser({})
    assert r.returncode == 0 and "1 skipped" in r.stdout, r.stdout[-2000:]
    assert "瀏覽器測試（node＋playwright）：通過 0、失敗 0、略過 1" in r.stdout
    r = _run_landing_without_browser({"REQUIRE_BROWSER": "1"})
    assert r.returncode != 0 and "1 error" in r.stdout and "skipped" not in r.stdout, r.stdout[-2000:]   # 在準備階段判失敗
    assert "必要的瀏覽器測試沒有執行（未驗證）" in r.stdout and "失敗 1、略過 0" in r.stdout


# ---------------- U03：回測頁快捷代號與輸入欄的原生語意 ----------------

def _bt_block():
    s = dashboard_part("20-body.html")
    return s[s.index('<div class="page" id="page-backtest">'):s.index("<!-- Diag -->")]


def test_u03_backtest_chips_are_buttons_with_label_and_live_region():
    b = _bt_block()
    assert "<a onclick" not in b                                # 沒有 href 的 a 不能用鍵盤操作
    chips = re.findall(r'<button type="button" class="bt-chip"[^>]*>', b)
    assert len(chips) == 4
    assert re.search(r'<label[^>]*for="bt-ticker"[^>]*>[^<]*股票代號', b)        # 看得到的標籤，不只靠 placeholder
    assert re.search(r'<form[^>]*id="bt-form"', b) and 'type="submit"' in b     # Enter 送出
    assert re.search(r'id="bt-result"[^>]*aria-live="polite"', b)              # 進度與錯誤會被讀出


def test_u03_chip_focus_style_visible():
    css = dashboard_part("11-style-skins-a.html")
    assert re.search(r"\.bt-chip:focus-visible\{outline:2px solid", css)
