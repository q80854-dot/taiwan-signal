"""ETF 專區（12/27）：官方資料解析、分類、規模估算只在資料齊全時算、抓不到沿用上一份並標明、缺值排最後。"""
import json
import subprocess

import pytest

import etf_info
from tests._appsrc import dashboard_part


def _raw(code, kind="國內成分證券指數股票型基金", idx="臺灣50指數", units="1000000", date="1151225"):
    return {"出表日期": date, "基金代號": code, "基金類型": kind, "標的指數/追蹤指數名稱": idx, "發行單位數/轉換數": units, "上市日期": "0920630"}


def test_category_uses_code_suffix_then_official_kind():
    c = etf_info.category
    assert [c(x) for x in ("00710B", "00631L", "00632R", "00635U", "00400A", "00982D", "006201")] == ["bond", "lev", "lev", "fut", "active", "bond", "other"]
    assert c("0050", "國內成分證券指數股票型基金") == "tw" and c("00646", "國外成分證券指數股票型基金") == "foreign"
    assert c("00625K", "國外成份/加掛外幣證券指數股票型基金") == "foreign" and c("00999T", "國外成分證券平衡型指數股票型基金") == "other"


def test_parse_and_size_only_when_complete():
    d = etf_info.parse([_raw("0050"), _raw("00646", idx="元大S&amp;P500"), _raw("00625K"), _raw("00631L", units="0"), _raw("2330"), _raw("00400A", idx="不適用"), "x"])
    assert d["date"] == "2026-12-25" and "2330" not in d["funds"] and d["funds"]["0050"]["listed"] == "2003-06-30"
    assert d["funds"]["00646"]["index"] == "元大S&P500" and d["funds"]["00400A"]["index"] == ""
    u = [{"code": c, "is_etf": True, "close": p, "trade_value": v} for c, p, v in
         (("0050", 60.0, 5e9), ("00625K", 3.1, None), ("00631L", 200.0, 1e9), ("006201", 20.0, 1e6), ("00646", None, None))] + [{"code": "2330", "is_etf": False, "close": 1}]
    r = {x["code"]: x for x in etf_info.rows(u, d, [{"code": "0050", "date": "2027-01-05", "cash": "1.5"}, {"code": "0050", "date": "2027-01-09", "cash": "9"}])}
    assert "2330" not in r and r["0050"]["size"] == 60_000_000 and (r["0050"]["ex_date"], r["0050"]["ex_cash"]) == ("2027-01-05", 1.5)
    assert all(r[c]["size"] is None for c in ("00625K", "00631L", "006201", "00646")) and r["00646"]["price"] is None and r["006201"]["index"] is None


def test_failure_keeps_last_good_and_says_stale(monkeypatch):
    import company_info
    from state_store import store
    good = [_raw(f"00{i:03d}") for i in range(60)]
    seq = [good, RuntimeError("HTTP 500"), [_raw("0050")]]

    def fake(url, timeout=0, tries=0):
        v = seq.pop(0)
        if isinstance(v, Exception):
            raise v
        return v
    monkeypatch.setattr(company_info, "_get_json", fake)
    monkeypatch.setattr(etf_info, "_mem", {})
    a = etf_info.get_info()
    assert not a["stale"] and len(a["funds"]) == 60 and etf_info.get_info() is a and len(seq) == 2      # 期限內不重抓
    for _ in range(2):                                                                                  # 抓取失敗、被截斷都沿用
        etf_info._mem.clear()
        b = etf_info.get_info()
        assert b["stale"] and len(b["funds"]) == 60 and b["date"] == "2026-12-25"
    assert len(store.get_meta(etf_info.META)["funds"]) == 60


def test_missing_values_sort_last_and_search():
    src = dashboard_part("47-etf.js")
    fn = src[src.index("function etfPick("):src.index("const etfAmt=")]
    js = fn + """const L=[{code:'0050',name:'元大台灣50',index:'臺灣50指數',cat:'tw',value:5},{code:'0056',name:'元大高股息',cat:'tw',value:null},{code:'00646',name:'S&P500',cat:'foreign',value:9}];
      const f=(o)=>etfPick(L,Object.assign({q:'',cat:'all',k:'value',dir:-1},o)).map(r=>r.code);
      console.log(JSON.stringify([f({}),f({dir:1}),f({q:'台灣50'}),f({q:'s&p'}),f({cat:'tw'}),f({q:'2330'})]))"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert json.loads(r.stdout) == [["00646", "0050", "0056"], ["0050", "00646", "0056"], ["0050"], ["00646"], ["0050", "0056"], []]


def test_page_is_registered():
    assert 'id="page-etf"' in dashboard_part("20-body.html") and 'data-go="etf"' in dashboard_part("17-body-pages.html")
    s = dashboard_part("31-search.js")
    assert "['etf','ETF 專區'" in s and "if(id==='etf')" in s and "'etf'" not in s.split("const _OWN_PAGES=")[1].split("];")[0]
