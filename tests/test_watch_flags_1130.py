"""2026-11-30 自選股交易警示：被列入處置／注意／變更交易／暫停交易／停資停券時，標示並說明原因（官方來源），
新列入時推 Telegram；以及報價 ≤0（盤中未成交）不得顯示成 0.00。"""
import app as app_module
import market_extras as mx
import members
from state_store import store

PUNISH = [{"Number": "1", "Date": "1151124", "Code": "9981", "Name": "測處", "NumberOfAnnouncement": "1",
           "ReasonsOfDisposition": "連續三次", "DispositionPeriod": "115/11/25～115/12/01",
           "DispositionMeasures": "第一次處置", "Detail": "１處置原因：連續三個營業日達注意標準"}]
NOTICE = [{"Number": "1", "Code": "9982", "Name": "測注", "NumberOfAnnouncement": "1",
           "TradingInfoForAttention": "最近六個營業日累積收盤價漲幅達25%", "Date": "1151128", "ClosingPrice": "50", "PE": "10"},
          {"Number": "2", "Code": "9982", "Name": "測注", "NumberOfAnnouncement": "1",
           "TradingInfoForAttention": "當日週轉率過高", "Date": "1151128", "ClosingPrice": "50", "PE": "10"}]


def test_twse_disposal_and_attention_parsed_with_reasons(monkeypatch):
    def fake_get(url, timeout=None):
        if url.endswith("announcement/punish"):
            return PUNISH
        if url.endswith("announcement/notice"):
            return NOTICE
        return []
    monkeypatch.setattr(mx, "_get", fake_get)
    v = mx.build_flags()
    assert "上市處置注意" not in " ".join(v["errors"])
    d = v["twse_disposal"]["9981"]
    assert d["reason"] == "連續三次" and d["period"] == "115/11/25～115/12/01" and d["measures"] == "第一次處置"
    a = v["twse_attention"]["9982"]
    assert "漲幅達25%" in a["reason"] and "週轉率" in a["reason"]                 # 同一檔多條注意標準合併
    assert "twse_disposal" in mx._EXCLUDE_DICT_KEYS                              # 抓取失敗時沿用上一份


def test_flag_details_levels_and_reasons():
    fx = {"twse_disposal": {"9981": {"period": "115/11/25～115/12/01", "reason": "連續三次", "measures": "第一次處置"}},
          "otc_attention": {"9982": {"period": "2026-11-28", "reason": "漲幅異常"}},
          "halt": {"9983": {"from": "2026-11-30 09:00:00", "to": None}},
          "altered": ["9984"], "margin_stop": {"9985": {"from": "2026-11-28", "to": "2026-12-05", "reason": "股東會"}}}
    f = {c: members.flag_details(c, fx, {"9986"}) for c in ("9981", "9982", "9983", "9984", "9985", "9986", "9999")}
    assert f["9981"][0]["label"] == "處置股" and f["9981"][0]["level"] == "fail" and f["9981"][0]["reason"] == "連續三次"
    assert f["9982"][0]["label"] == "注意股" and f["9982"][0]["level"] == "warn"
    assert f["9983"][0]["label"] == "暫停交易" and "未定" in f["9983"][0]["period"]
    assert f["9984"][0]["label"] == "變更交易" and f["9985"][0]["reason"] == "股東會"
    assert f["9986"][0]["reason"].endswith("（原因待官方明細）")                      # 只在排除名單：不編造原因
    assert f["9999"] == []


def test_watch_flag_alerts_seed_then_push_once(monkeypatch):
    sent, ev = [], []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append(msg))
    monkeypatch.setattr(store, "add_event", lambda *a, **k: ev.append(a))
    fx = {"date": "2026-11-30", "twse_disposal": {}, "twse_attention": {}}
    monkeypatch.setattr(mx, "get_flags", lambda force=False: fx)
    old = (store.get_meta("watch_flags_seen"), store.get_meta("watch_flags_seeded"))
    try:
        store.set_meta("watch_flags_seen", [])
        store.set_meta("watch_flags_seeded", None)
        app_module._watch_flag_alerts({"9981"})                                     # 首次：只建檔
        assert sent == [] and store.get_meta("watch_flags_seeded")
        fx["twse_disposal"] = {"9981": {"name": "測處", "period": "115/11/25～115/12/01", "reason": "連續三次",
                                        "measures": "第一次處置"}}
        app_module._watch_flag_alerts({"9981"})
        assert len(sent) == 1 and "處置股" in sent[0] and "原因：連續三次" in sent[0] and "措施：第一次處置" in sent[0]
        app_module._watch_flag_alerts({"9981"})                                     # 同一事件不重推
        assert len(sent) == 1
        app_module._watch_flag_alerts({"9982"})                                     # 不在自選股＝不推
        assert len(sent) == 1
    finally:
        store.set_meta("watch_flags_seen", old[0])
        store.set_meta("watch_flags_seeded", old[1])


def test_zero_price_is_missing_not_zero(monkeypatch):
    import stock_universe
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda *a, **k: [
        {"code": "9991", "name": "零價", "market": "TWSE", "close": 0, "change_pct": 0.0},
        {"code": "9992", "name": "正常", "market": "TWSE", "close": 100.0, "change_pct": 1.0}])
    monkeypatch.setattr(mx, "get_flags", lambda force=False: {})
    monkeypatch.setattr(members, "_overlay_fresh_quotes", lambda rows: None)
    rows = {r["code"]: r for r in members.build_rows([{"code": "9991"}, {"code": "9992"}])}
    assert rows["9991"]["price"] is None and rows["9991"]["change_pct"] is None
    assert rows["9992"]["price"] == 100.0 and rows["9992"]["flag_details"] == []


def test_page_layout_has_feed_and_warnings():
    html = open("templates/dashboard.html", encoding="utf-8").read()
    for frag in ('id="wlx"', 'id="wlx-p-news"', 'id="wlx-p-sig"', 'id="my-alerts-card"', 'id="watchlist-container"',
                 "function wlxFlagTags", "function wlxWarnBlock", "trend:'走勢'"):
        assert frag in html, frag
    assert 'id="wl9"' not in html and 'id="wln"' not in html                         # 重複的走勢卡、獨立公告卡已併入
