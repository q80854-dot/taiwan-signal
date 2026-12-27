"""2026-12-04 會員視角審查（Claude 代理）後修正：會員畫面不出現技術錯誤原文。

1) 下單前質檢（/api/signal_check，會員可用）抓資料出錯時，項目說明是固定中文，不帶 Python 例外原文。
2) 會員頁（排行榜熱力圖、法人排行、基本面雷達、質檢視窗）的載入錯誤只顯示中文；瀏覽器英文錯誤改固定中文。
3) 個股頁即時報價抓不到時，不重複括號、不提內部來源名稱。
"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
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
    src = app_source()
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
    # 12/27：隱藏的舊期權卡已移除，同樣的保護改看現在這張卡：缺值由 v5S 顯示「—」、選擇權日期不同時另標
    assert "賣權 ${v5S((O['外資及陸資']||{}).put_net_oi)}" in HTML and "const v5S=(v,dg=0)=>{const n=v5Num(v);if(n==null)return '—'" in HTML
    assert "const x6OtherDay=(d,ref)=>d&&ref&&d!==ref?" in HTML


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


# ── 12/04 速度：/api/positions 同時進來的請求只算一次、結果共用 15 秒 ──
def test_positions_computed_once_for_concurrent_and_repeat_requests(monkeypatch):
    import threading
    import time as _t
    import app as app_module
    calls = []

    def slow_payload():
        calls.append(1)
        _t.sleep(0.3)
        return {"open": [], "closed": [], "account": {}, "account_balance": 1, "max_positions": 5}

    monkeypatch.setattr(app_module, "_positions_payload", slow_payload)
    app_module._POS_CACHE.update(at=0.0, data=None)
    c = app_module.app.test_client()
    out = []
    ts = [threading.Thread(target=lambda: out.append(c.get("/api/positions").status_code)) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert out == [200] * 4 and len(calls) == 1
    assert c.get("/api/positions").status_code == 200 and len(calls) == 1
    import protect
    protect.clear_cache()                                            # 外層 protect 回應快取另計
    app_module._POS_CACHE["at"] -= app_module._POS_TTL + 1          # 過期後重算
    c.get("/api/positions")
    assert len(calls) == 2


def test_positions_error_is_not_cached(monkeypatch):
    import app as app_module

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(app_module, "_positions_payload", boom)
    app_module._POS_CACHE.update(at=0.0, data=None)
    r = app_module.app.test_client().get("/api/positions")
    assert r.status_code == 503 and app_module._POS_CACHE["data"] is None   # 12/05：讀不到回 503（不再是 500）


def test_positions_db_read_failure_is_503_not_empty(monkeypatch):
    """Codex 12/05：資料庫讀不到時原本回空清單（200）並快取 → 會員看到「目前沒有進行中的訊號」。"""
    import app as app_module
    import state_store

    def _down(self, *a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(state_store.StateStore, "_conn", _down)
    app_module._POS_CACHE.update(at=0.0, data=None)
    r = app_module.app.test_client().get("/api/positions")
    assert r.status_code == 503 and app_module._POS_CACHE["data"] is None
    assert "open" not in (r.get_json() or {})


def test_positions_open_query_failure_alone_is_503(monkeypatch):
    """只有未平倉查詢失敗（最近訊號正常）也要回 503，且 protect 改寫後仍保留 positions_unreadable 代碼。"""
    import app as app_module
    from state_store import store

    def _open(*a, strict=False, **k):
        if strict:
            raise RuntimeError("db down")
        return []
    monkeypatch.setattr(store, "get_recent_signals", lambda *a, **k: [])
    monkeypatch.setattr(store, "get_open_signals", _open)
    app_module._POS_CACHE.update(at=0.0, data=None)
    r = app_module.app.test_client().get("/api/positions")
    assert r.status_code == 503 and app_module._POS_CACHE["data"] is None
    assert r.get_json() == {"error": "伺服器暫時無法處理，請稍後再試", "code": "positions_unreadable"}


def test_positions_recent_query_failure_alone_is_503(monkeypatch):
    """Claude 審查 12/05：只有最近訊號查詢失敗（未平倉正常）也要回 503。"""
    import app as app_module
    from state_store import store

    def _recent(*a, strict=False, **k):
        if strict:
            raise RuntimeError("db down")
        return []
    monkeypatch.setattr(store, "get_recent_signals", _recent)
    monkeypatch.setattr(store, "get_open_signals", lambda *a, **k: [])
    app_module._POS_CACHE.update(at=0.0, data=None)
    r = app_module.app.test_client().get("/api/positions")
    assert r.status_code == 503 and app_module._POS_CACHE["data"] is None


def test_recent_signals_strict_raises(monkeypatch, tmp_path):
    import state_store as ss
    st = ss.StateStore.__new__(ss.StateStore)

    def _down(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(ss.StateStore, "_conn", _down)
    monkeypatch.setattr(ss.StateStore, "_read_failed", lambda self: None, raising=False)
    assert st.get_recent_signals() == []
    import pytest
    with pytest.raises(RuntimeError):
        st.get_recent_signals(strict=True)


def test_protect_drops_unknown_5xx_codes():
    import json
    import protect
    from flask import Flask, jsonify
    a = Flask("t")

    @a.route("/api/x")
    def _x():
        return jsonify({"error": "boom detail", "code": "secret_trace"}), 500
    a.after_request(protect.after)
    r = a.test_client().get("/api/x")
    assert json.loads(r.get_data()) == {"error": "伺服器暫時無法處理，請稍後再試"}


def test_positions_frontend_treats_non_ok_as_failure():
    import os
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"),
               encoding="utf-8").read()
    fp = src[src.index("async function fetchPositions"):src.index("async function renderPortfolioRisk")]
    assert "if(!r.ok)throw" in fp
    v4 = src[src.index("async function v4oPositions"):]
    assert "if(!r.ok)throw" in v4[:700]   # 12/07 方案 B 加了身分晚到重試的註解，視窗放寬
    fr = src[src.index("async function fetchRisk"):]
    assert "if(!r.ok)throw" in fr[:500]
    assert "L.pos?'目前沒有追蹤中的部位':'持倉資料暫時讀不到'" in src
    assert ("fetch('/api/positions').then(r=>{if(!r.ok)throw new Error(r.status);return r.json();})"
            ".then(d=>setEl('pos-count-badge'") in src


def test_positions_warm_only_in_market_hours(monkeypatch):
    import app as app_module
    import realtime
    calls = []
    monkeypatch.setattr(app_module, "_positions_payload", lambda: calls.append(1) or {"open": []})
    app_module._POS_CACHE.update(at=0.0, data=None)
    monkeypatch.setattr(realtime, "market_open", lambda dt=None: False)
    app_module.job_positions_warm()
    assert calls == [] and app_module._POS_CACHE["data"] is None
    monkeypatch.setattr(realtime, "market_open", lambda dt=None: True)
    app_module.job_positions_warm()
    assert calls == [1] and app_module._POS_CACHE["data"] == {"open": []}

    def boom():
        raise RuntimeError("yahoo down")

    monkeypatch.setattr(app_module, "_positions_payload", boom)
    app_module.job_positions_warm()                     # 失敗只寫 log，不拋出


def test_positions_warm_is_scheduled_quietly():
    src = app_source()
    assert 'id="positions_warm"' in src and 'minute="*/4"' in src
    i = src.index("_MISSED_QUIET = {")
    assert '"positions_warm"' in src[i:i + 400]


def test_warm_watch_ohlcv_dedupes_and_caps(monkeypatch):
    import members as m
    m.ensure_tables()
    with m._store()._conn() as conn:
        for sub, code in (("a", "2330"), ("b", "2330"), ("a", "2317"), ("c", "6505")):
            conn.execute("INSERT INTO member_watch (sub, grp, code, name, market, added_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (sub, "預設", code, code, "TWSE", "2026-12-04T00:00:00"))
    seen = []
    monkeypatch.setattr(m, "_card_metrics", lambda code, market: seen.append(code) or {})
    try:
        assert m.warm_watch_ohlcv(2) == 2
        assert "2330" in seen                                        # 加入人數最多的優先
        assert len(seen) == 2 and len(set(seen)) == 2
    finally:
        with m._store()._conn() as conn:
            conn.execute("DELETE FROM member_watch WHERE sub IN ('a','b','c')")


def test_index_history_concurrent_requests_fetch_once(monkeypatch):
    """2026-12-04 正式站紀錄：一次載入有兩個並行 /api/index/history?months=14，各花 8 秒。改成同時進來只算一次。"""
    import threading
    import time as _t
    import app as app_module
    import data_fetcher
    calls = []

    def slow_hist(months):
        calls.append(months)
        _t.sleep(0.3)
        return [("20261203", 1.0, 2.0, 0.5, 1.5)]

    monkeypatch.setattr(data_fetcher, "twse_index_history", slow_hist)
    monkeypatch.setattr(data_fetcher, "twse_market_value", lambda n: {})
    c = app_module.app.test_client()
    out = []
    ts = [threading.Thread(target=lambda: out.append(c.get("/api/index/history?months=14").status_code)) for _ in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert out == [200] * 3 and len(calls) == 1


def test_state_and_turnover_use_shared_single_flight_cache():
    src = app_source()
    for route, fn in (("/api/state", "api_state"), ("/api/market/turnover", "api_market_turnover"),
                      ("/api/index/history", "api_index_history")):
        m = re.search(r'@app\.route\("' + re.escape(route) + r'"\)\n@_shared_cache\((\d+)\)[^\n]*\ndef ' + fn, src)
        assert m, route
    assert int(re.search(r'@app\.route\("/api/state"\)\n@_shared_cache\((\d+)\)', src).group(1)) <= 5   # 掃描狀態不能舊太久


def test_worst_case_all_unknown_shows_unknown_not_zero():
    """Codex 12/05：全部部位缺停損（已知部分為 0）時顯示「未知」，不顯示「0%＋未知」。"""
    import os
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"),
               encoding="utf-8").read()
    assert "(d.worst_case_incomplete&&!d.worst_case_loss)?'未知'" in src


def test_risk_page_503_after_success_clears_old_tables():
    """Codex 12/05 第 3 輪：先成功載入（有持倉或零持倉），再遇 503 時，兩張表不可留著上次的內容。
    實際用 Node 執行 fetchRisk（不是只比對字串）。"""
    import json
    import os
    import re
    import shutil
    import subprocess
    if not shutil.which("node"):
        if os.environ.get("CI"):
            raise AssertionError("CI 需要 node")
        import pytest
        pytest.skip("沒有 node")
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"),
               encoding="utf-8").read()
    esc = re.search(r"const escH=.*?;\n", src).group(0)
    fr = src[src.index("async function fetchRisk"):src.index("async function addInstEvents")]
    js = esc + fr + """
    const els={};const document={getElementById:id=>(els[id]=els[id]||{innerHTML:''})};
    let resp;globalThis.fetch=async()=>resp;
    (async()=>{const out=[];
      for(const open of [[{code:'2330',name:'台積電',sector:'半導體',risk_twd:1000,r_now:0.5,last:1,stop:0.9}],[]]){
        resp={ok:true,json:async()=>({open})};await fetchRisk();
        const before=[els['risk-sec'].innerHTML,els['risk-pos'].innerHTML];
        resp={ok:false,status:503,json:async()=>({error:'x'})};await fetchRisk();
        out.push({before,kpi:els['risk-kpi'].innerHTML,sec:els['risk-sec'].innerHTML,pos:els['risk-pos'].innerHTML});}
      console.log(JSON.stringify(out));})();"""
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert "台積電" in out[0]["before"][1] and "目前沒有持倉" in out[1]["before"][1]
    for o in out:
        assert "載入失敗" in o["kpi"]
        assert "持倉資料暫時讀不到" in o["sec"] and "持倉資料暫時讀不到" in o["pos"]
        assert "台積電" not in o["pos"] and "目前沒有持倉" not in o["sec"] + o["pos"]
