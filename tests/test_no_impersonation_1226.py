"""12/26 站主核准：全站不偽裝瀏覽器、不關閉憑證檢查、不用 curl_cffi；連線身分統一誠實標示。"""
import glob
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = "Mozilla/5.0 (compatible; TaiwanSignal/1.0)"


def _prod_py():
    out = []
    for p in glob.glob(os.path.join(ROOT, "**", "*.py"), recursive=True):
        rel = os.path.relpath(p, ROOT)
        if rel.startswith(("tests", ".claude", "scripts", "venv", ".venv")) or "/site-packages/" in p:
            continue
        out.append((rel, open(p, encoding="utf-8").read()))
    return out


def _code_only(src: str) -> str:
    """去掉註解與字串說明，只檢查真正執行的程式。"""
    src = re.sub(r'"""[\s\S]*?"""', "", src)
    return "\n".join(l.split("#", 1)[0] for l in src.splitlines())


def test_no_impersonation_or_tls_off():
    bad = []
    for rel, src in _prod_py():
        code = _code_only(src)
        for pat in (r"\bimpersonate\s*=", r"from curl_cffi", r"import curl_cffi", r"verify\s*=\s*False",
                    r"disable_warnings\(", r"cloudscraper", r"undetected"):
            if re.search(pat, code):
                bad.append(f"{rel}: {pat}")
    assert not bad, bad


def test_no_browser_user_agent():
    bad = []
    for rel, src in _prod_py():
        for m in re.finditer(r'"User-Agent"\s*:\s*"([^"]*)"', src):
            ua = m.group(1)
            if re.search(r"Chrome/|Safari/|Firefox/|AppleWebKit|Windows NT|X11", ua) or ua == "Mozilla/5.0":
                bad.append(f"{rel}: {ua}")
    assert not bad, bad


def test_known_exception_yfinance_is_documented():
    """12/26 查證：yfinance 相依 curl_cffi、內部固定 impersonate="chrome"。這不是本站程式碼，上面的掃描看不到；
    在換掉 Yahoo 這條路之前，requirements.txt 必須照實寫出這個例外（不可以再寫成「全站都不偽裝」）。
    哪天 yfinance 從 requirements 拿掉，這個測試就可以刪。"""
    req = open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8").read()
    if "yfinance" not in req:
        return
    assert "內建瀏覽器模擬" in req and "還沒處理的例外" in req


def test_curl_cffi_not_in_requirements():
    """本站不直接使用它：不可列為需要的套件。constraints.txt 只固定 yfinance 帶進來的那一份的版本與指紋（1/1，不會因此多裝）。"""
    req = open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8").read().lower().replace("-", "_")
    con = open(os.path.join(ROOT, "constraints.txt"), encoding="utf-8").read().lower().replace("-", "_")
    assert "curl_cffi" not in req and con.count("\ncurl_cffi==") == 1


def test_mops_security_page_is_blocked_not_bypassed(monkeypatch):
    import fundamentals as F

    class _R:
        status_code = 307
        content = "因為安全性考量，您所執行的頁面無法呈現。FOR SECURITY REASONS".encode("utf-8")
        headers = {"Content-Type": "text/html"}

    calls = []
    monkeypatch.setattr(F.requests, "get", lambda *a, **k: calls.append(k) or _R())
    F._MOPS_BLOCK.update(until=0.0, since=None, n=0, loaded=True)
    assert F._mops_get("https://mopsov.twse.com.tw/x") is None
    assert calls[0]["allow_redirects"] is False and calls[0]["headers"]["User-Agent"] == UA
    assert F._mops_get("https://mopsov.twse.com.tw/y") is None and len(calls) == 1, "冷卻中不再打"
    assert F._fetch_mops_period("11511") == {}
    F.block_cooldown.clear(F._MOPS_BLOCK, F._MOPS_BLOCK_META)


def test_tpex_monthly_revenue_retries_honestly(monkeypatch):
    import fundamentals as F
    import requests as _rq

    class _OK:
        status_code = 200

        def json(self):
            return [{"公司代號": "1240", "資料年月": "11511", "營業收入-當月營收": "1"}]

    seq = [_rq.Timeout("slow"), _OK()]
    calls = []

    def _get(url, **k):
        calls.append(k)
        x = seq.pop(0)
        if isinstance(x, Exception):
            raise x
        return x

    monkeypatch.setattr(F.requests, "get", _get)
    monkeypatch.setattr(F.time, "sleep", lambda s: None)
    out = F._fetch_tpex_monthly_revenue()
    assert "1240" in out and len(calls) == 2
    assert all("verify" not in k for k in calls)
