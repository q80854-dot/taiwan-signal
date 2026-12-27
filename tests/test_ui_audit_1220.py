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
    for name in ("pytest-part", "browser-part"):
        runs = re.findall(r"\n +(?:- run: )?(python -m pytest[^\n]*)", jobs[name])
        assert runs and all(" -ra" in r for r in runs), runs      # 每次都印出跳過原因摘要


def test_ci_shards_cover_every_test_file_exactly_once():
    """12/27 D6：分組同時跑。每個測試檔剛好在一組；瀏覽器工作涵蓋所有以 _have_playwright 決定略過的檔案。"""
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    try:
        import ci_shard
    finally:
        sys.path.pop(0)
    jobs = _jobs(_wf())
    every = {"tests/" + f for f in os.listdir(os.path.join(ROOT, "tests")) if f.startswith("test_") and f.endswith(".py")}
    need = set()
    for f in every:
        with open(os.path.join(ROOT, f), encoding="utf-8") as fh:
            if re.search(r"(skipif\(not |if not )_have_playwright\(\)", fh.read()):
                need.add(f)
    assert "tests/test_landing_browser.py" in need and "tests/test_ui_audit_1220_browser.py" in need
    for kind, want in (("pytest", every), ("browser", need)):
        job = jobs[kind + "-part"]
        parts = [int(x) for x in re.search(r"part: \[([\d, ]+)\]", job).group(1).split(",")]
        n = int(re.search(r"ci_shard\.py %s \$\{\{ matrix\.part \}\} (\d+)" % kind, job).group(1))
        assert parts == list(range(1, n + 1)), "矩陣的組數和分組程式的組數要一致，否則會漏跑"
        got = [f for g in ci_shard.split(kind, n) for f in g]
        assert len(got) == len(set(got)) and set(got) == want and all(ci_shard.split(kind, n))
        assert set(ci_shard.WEIGHT[kind]) <= {os.path.basename(f) for f in want}, "WEIGHT 列了不存在的檔案"
        # 合併條件看的彙總工作：前面沒過也要執行並報失敗，不能變成「略過」（略過會被當作通過）
        gate = jobs[kind]
        assert f"needs: {kind}-part\n" in gate and "if: always()" in gate
        assert f'test "${{{{ needs.{kind}-part.result }}}}" = success' in gate
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "ci_shard.py"), "pytest", "4", "3"], capture_output=True, text=True)
    assert r.returncode != 0 and not r.stdout


def test_ci_test_tools_are_pinned():
    with open(os.path.join(ROOT, "requirements-ci.txt"), encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    assert lines and all(re.fullmatch(r"[A-Za-z0-9_.-]+==[\d.]+", ln) for ln in lines), lines
    assert any(ln.startswith("pytest==") for ln in lines)
    wf = "\n".join(ln.split("#", 1)[0] for ln in _wf().splitlines())
    assert wf.count("pip install -r requirements.txt -r requirements-ci.txt") == wf.count("pip install") == 2


def test_u05_browser_job_requires_browser():
    """獨立瀏覽器工作：設 REQUIRE_BROWSER=1、在 repo 根目錄裝固定版本的 Playwright 與 chromium。"""
    jobs = _jobs(_wf())
    b = jobs["browser-part"]
    assert re.search(r"\n    env:\n      REQUIRE_BROWSER: \"1\"\n", b), b    # 工作層級：每個步驟都看得到
    assert "actions/setup-node@" in b and "- run: npm ci --ignore-scripts" in b
    assert "- run: npx playwright install --with-deps chromium" in b
    # 主 pytest 工作不裝瀏覽器（不拖慢）
    steps = "\n".join(ln for ln in jobs["pytest-part"].splitlines() if not ln.lstrip().startswith("#"))
    assert "playwright" not in steps and "npm" not in steps and "REQUIRE_BROWSER" not in steps
    # 版本固定：package.json 寫確切版本、lock 檔一致；node_modules 不進版控
    import json
    with open(os.path.join(ROOT, "package.json"), encoding="utf-8") as f:
        ver = json.load(f)["devDependencies"]["playwright"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", ver), ver
    with open(os.path.join(ROOT, "package-lock.json"), encoding="utf-8") as f:
        lock = json.load(f)["packages"]
    assert lock["node_modules/playwright"]["version"] == ver == lock["node_modules/playwright-core"]["version"]
    with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as f:
        assert "node_modules/" in f.read().split()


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
