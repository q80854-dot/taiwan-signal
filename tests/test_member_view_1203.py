"""2026-12-03 一般會員視角檢查（星展試用前）：
1) 自選股頁「加入建議」用到的 WL_HOT 必須有定義（之前未定義 → 新會員自選股頁 JS 錯誤、建議不顯示）。
2) 站主專用 API（/api/risk/portfolio、/api/source_health）前端只在確認是站主後才請求，一般會員不發請求（避免 403）。
"""
import pathlib
import re

HTML = (pathlib.Path(__file__).resolve().parent.parent / "templates" / "dashboard.html").read_text(encoding="utf-8")


def _func_body(name: str) -> str:
    i = HTML.index(f"async function {name}(")
    return HTML[i:i + 900]


def test_wl_hot_defined_with_real_codes():
    m = re.search(r"const WL_HOT=\[(.*?)\];", HTML)
    assert m, "WL_HOT 未定義"
    pairs = re.findall(r"\['(\w+)','([^']+)'\]", m.group(1))
    assert len(pairs) >= 6
    codes = [c for c, _ in pairs]
    assert len(set(codes)) == len(codes)
    assert ("2330", "台積電") in pairs and ("0050", "元大台灣50") in pairs
    # 定義要出現在使用之前（const 不會提升）
    assert HTML.index("const WL_HOT=") < HTML.index("WL_HOT.forEach")


def test_owner_only_fetches_are_guarded():
    for fn, url in (("renderPortfolioRisk", "/api/risk/portfolio"), ("pollSourceHealth", "/api/source_health")):
        body = _func_body(fn)
        assert url in body
        assert body.index("await _ownerNow()") < body.index(url), fn


def test_owner_now_waits_for_identity():
    i = HTML.index("async function _ownerNow(")
    body = HTML[i:i + 300]
    assert "_meLoaded" in body and "loadMe()" in body and "is-owner" in body
