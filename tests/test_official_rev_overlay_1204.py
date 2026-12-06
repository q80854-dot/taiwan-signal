"""會計觀察員 #3（12/04）：最新月份營收年增以官方為準（金融業 IFRS 17 重編去年數，FinMind 自算會差很多）。"""
import finmind_data as fd
import fundamentals


def _pack():
    lt = {"ym": "2026-10", "revenue": 1.0, "yoy": -74.5, "mom": 1.0}
    return {"revenue": {"ok": True, "latest": lt, "months": [lt], "ytd_yoy": -10.6}}


def test_overlay_uses_official_when_month_matches(monkeypatch):
    monkeypatch.setitem(fundamentals._cache, "monthly_revenue",
                        {"data": {"2881": {"period": "11510", "yoy_pct": -83.43, "cum_yoy_pct": 21.52}}, "at": 0})
    out = _pack()
    fd._official_revenue_overlay("2881", out)
    r = out["revenue"]
    assert r["latest"]["yoy"] == -83.4 and r["months"][-1]["yoy"] == -83.4
    assert r["ytd_yoy"] == 21.5 and r["latest_official"] is True


def test_overlay_skips_other_month_or_missing(monkeypatch):
    monkeypatch.setitem(fundamentals._cache, "monthly_revenue",
                        {"data": {"2881": {"period": "11509", "yoy_pct": 5.0, "cum_yoy_pct": 6.0}}, "at": 0})
    out = _pack()
    fd._official_revenue_overlay("2881", out)
    assert out["revenue"]["latest"]["yoy"] == -74.5 and out["revenue"]["ytd_yoy"] == -10.6
    fd._official_revenue_overlay("9999", out)
    assert "latest_official" not in out["revenue"]


def _html():
    import pathlib
    return pathlib.Path(__file__).resolve().parents[1].joinpath("templates", "dashboard.html").read_text(encoding="utf-8")


def test_quarter_table_flags_tiny_base():
    h = _html()                     # 12/06：超過 +400% 照實顯示數值，旁加小字「基期低」（不再只寫「基期過低」）
    assert "增幅逾 400%" in h and "(+v>400?v5LowB:'')" in h    # 12/06 Codex：高成長不一定是低基期，改寫事實


def test_radar_missing_axis_is_dash_not_zero():
    s = _html()
    assert "k.length?Math.round(k.filter(c=>c.ok).length/k.length*100):0;" not in s
    assert s.count("${x[1]==null?'—':x[1]}") == 1   # 研究頁財務體質雷達
    assert "${x[1]==null?(_na(i)?'不適用':'—'):x[1]}" in s   # 12/06：篩選頁雷達，金融股安全／現金流標「不適用」，其餘缺值仍是「—」
    assert "個面向沒有資料" in s     # 12/06：基本面篩選雷達缺面向不畫 0、不給綜合分（文案改寫）


def test_taiwan_terms_for_ratios():
    import inspect
    src = inspect.getsource(fd)
    assert "每股收益" not in src and "淨資產收益率" not in src and "股東權益報酬率" in src
