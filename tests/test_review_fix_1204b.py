"""2026-12-04 會員視角審查（Claude 代理）後修正：會員畫面不出現技術錯誤原文。

1) 下單前質檢（/api/signal_check，會員可用）抓資料出錯時，項目說明是固定中文，不帶 Python 例外原文。
2) 會員頁（排行榜熱力圖、法人排行、基本面雷達、質檢視窗）的載入錯誤只顯示中文；瀏覽器英文錯誤改固定中文。
3) 個股頁即時報價抓不到時，不重複括號、不提內部來源名稱。
"""
import pathlib
import re

import health

ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML = (ROOT / "templates" / "dashboard.html").read_text(encoding="utf-8")


def test_signal_check_hides_exception_text(monkeypatch):
    import data_fetcher
    import stock_universe
    from state_store import store

    monkeypatch.setattr(store, "get_recent_signals",
                        lambda **k: [{"code": "2330", "ticker": "2330.TW", "direction": "buy",
                                      "entry_price": 100.0, "stop_loss": 95.0, "status": "active"}])
    monkeypatch.setattr(stock_universe, "get_stock_info_any", lambda tk: {"close": 100.0})

    def boom(*a, **k):
        raise IndexError("list index out of range")

    monkeypatch.setattr(data_fetcher, "fetch_ohlcv", boom)
    out = health.check_signal("2330")
    first = [c for c in out["checks"] if c["name"] == "價格與官方一致"][0]
    text = str(first)
    assert "list index out of range" not in text
    assert "暫時無法檢查" in text


def test_check_signal_has_no_raw_exception_detail():
    src = (ROOT / "health.py").read_text(encoding="utf-8")
    body = src[src.index("def check_signal"):]
    assert '"unknown", str(e))' not in body


def test_member_pages_use_chinese_only_error_helper():
    assert "function _uMsg(e)" in HTML
    for marker in ("document.getElementById('rk-heat').innerHTML='<div class=\"empty\">載入失敗：'",
                   "_rk.inst=d;}catch(e){el.innerHTML='<div class=\"empty\">載入失敗：'",
                   "質檢失敗：'"):
        i = HTML.index(marker)
        seg = HTML[i:i + 160]
        assert "_uMsg(e)" in seg and "e.message" not in seg, marker
    i = HTML.index('<tr><td colspan="10" style="text-align:center;padding:30px;color:var(--t3)">載入失敗：')
    assert "_uMsg(e)" in HTML[i:i + 160]


def test_umsg_keeps_chinese_and_replaces_english():
    m = re.search(r"function _uMsg\(e\)\{.*?\}", HTML)
    assert m and "\\u4e00-\\u9fff" in m.group(0) and "連線不穩" in m.group(0)


def test_live_quote_message_has_no_internal_source():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "證交所 MIS 與備援都失敗" not in src
    assert "⚠ 即時報價目前抓不到（${safe(q.error" not in HTML


# ── Codex 12/04 全系統審查：期交所選擇權日期與期貨日期分開 ──
import taifex as tf


def test_options_date_parsed_from_rows():
    rows = [{"Date": "20261203", "ContractCode": "臺指選擇權", "CallPut": "CALL", "Item": "外資及陸資", "OpenInterest(Net)": "1"},
            {"Date": "20261203", "ContractCode": "臺指選擇權", "CallPut": "PUT", "Item": "外資及陸資", "OpenInterest(Net)": "2"},
            {"Date": "20261204", "ContractCode": "其他", "CallPut": "PUT", "Item": "外資及陸資", "OpenInterest(Net)": "5"}]
    assert tf.options_date(rows) == "2026-12-03"
    assert tf.options_date([]) is None


def test_merge_keep_last_carries_options_date_with_old_options():
    old = {"options": {"外資及陸資": {"call_net_oi": 1}}, "options_date": "2026-12-03",
           "futures": {"date": "2026-12-03", "items": {"x": {}}}}
    new = {"futures": {"date": "2026-12-04", "items": {"x": {}}}, "options": {}}
    m = tf.merge_keep_last(new, old)
    assert "options" in m["stale"] and m["options_date"] == "2026-12-03"


def test_summary_exposes_options_date(monkeypatch):
    monkeypatch.setattr(tf, "get_taifex", lambda: {"futures": {"date": "2026-12-04", "items": {"投信": {"equiv_net_oi": 1, "tx_net_oi": 1}}},
                                                   "options": {"外資及陸資": {"call_net_oi": 3}}, "options_date": "2026-12-03",
                                                   "pcr": [], "errors": [], "stale": []})
    out = tf.summary()
    assert out["date"] == "2026-12-04" and out["options_date"] == "2026-12-03"


def test_option_cards_show_date_and_dash_for_missing():
    assert "外資臺指選擇權淨未平倉（口）${x6OtherDay(tx.options_date,tx.date)}" in HTML
    assert "o.put_net_oi||0" not in HTML
    assert "o.put_net_oi!=null?_sg(o.put_net_oi):'—'" in HTML
    assert "d.options_date&&d.options_date!==d.date" in HTML


# ── 會員視角審查：個股頁 xxx_error 欄位不給會員例外原文 ──
def test_member_instrument_error_fields_are_generic():
    import members
    raw = {"info_error": "HTTPSConnectionPool(host='openapi.twse.com.tw', port=443): Read timed out.",
           "fundamentals": {"peers_error": "KeyError: 'sector'"}, "db_error": True, "close": 100.0,
           "market_status": "data_error"}
    out = members._strip_internal(raw)
    assert out["info_error"] == members._GENERIC_ERR
    assert out["fundamentals"]["peers_error"] == members._GENERIC_ERR
    assert out["db_error"] is True and out["close"] == 100.0 and out["market_status"] == "data_error"
    assert "openapi.twse.com.tw" not in str(out) and "KeyError" not in str(out)


def test_frontend_does_not_read_error_fields():
    # 前端若日後要顯示某個 xxx_error，需改成讀中文欄位，不能依賴例外原文
    assert "_error" not in HTML
