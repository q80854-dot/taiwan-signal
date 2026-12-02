"""2026-12-02 使用者回報：搜尋「安泰銀」第一次報錯、要打中文名才找得到。
後端比對正規化＋排序；前端失敗會提示並重試、名稱可直接查個股。"""
import os

import stock_universe as su

U = [{"code": "2849", "name": "安泰銀", "volume_lots": 900}, {"code": "2330", "name": "台積電", "volume_lots": 30000},
     {"code": "28490", "name": "假", "volume_lots": 1}, {"code": "3008", "name": "大立光", "volume_lots": 5}]


def _q(monkeypatch, q):
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: U)
    return [x["code"] for x in su.screen_universe({"q": q})]


def test_name_variants_and_ranking(monkeypatch):
    assert _q(monkeypatch, "安泰銀") == ["2849"]
    assert _q(monkeypatch, "安泰銀行") == ["2849"]              # 打全名（比簡稱長）也找得到
    assert _q(monkeypatch, "安泰") == ["2849"]
    assert _q(monkeypatch, "臺積電") == ["2330"]                # 臺／台
    assert _q(monkeypatch, "２８４９")[0] == "2849"              # 全形數字
    assert _q(monkeypatch, "2849.TW")[0] == "2849"              # 帶市場後綴
    assert _q(monkeypatch, " 2849 ") == ["2849", "28490"]       # 完全相同的代號排第一
    assert _q(monkeypatch, "不存在的股") == []


def test_frontend_search_is_resilient():
    src = open(os.path.join(os.path.dirname(__file__), "..", "templates", "dashboard.html"), encoding="utf-8").read()
    assert "async function _gsFetch(q)" in src and "搜尋暫時沒有回應" in src     # 失敗自動重試一次、白話提示
    assert "if(seq!==_gsSeq)return;" in src                                     # 丟棄過期回應
    assert "function _gsEnterFallback(e)" in src                                # 代號直接 Enter 可開個股頁
    assert "正在找「" in src and "ticker=it[0].code" in src                     # 個股研究頁輸入名稱也能查
