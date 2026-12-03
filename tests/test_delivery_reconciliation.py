"""P0：sent→delivered 真對帳（2026-11-06）。
sent=1 只代表『排入推播』；delivered=1 才代表 Telegram 真的收下。push_signal 回傳 any_ok，
scanner 據此寫 shadow.delivered，使『sent=1 且 delivered=0』＝排了卻沒送達，可被查出。"""
import shadow
import telegram_bot as tb


# ── push_signal any_ok ──
def _patch_push(monkeypatch, send_ok=True, broadcast_n=1, admin=("A1",)):
    monkeypatch.setattr(tb, "TELEGRAM_FREE_CHANNEL", "", raising=False)
    monkeypatch.setattr(tb, "TELEGRAM_PAID_CHANNEL", "", raising=False)
    monkeypatch.setattr(tb, "broadcast", lambda text, tier="free": broadcast_n)
    monkeypatch.setattr(tb, "_load_subscribers", lambda: {"admin": list(admin), "free": [], "paid": []})
    monkeypatch.setattr(tb, "send_message", lambda cid, text, *a, **k: send_ok)
    monkeypatch.setattr(tb, "format_signal_paid", lambda sig, private=True: "msg")
    monkeypatch.setattr(tb.time, "sleep", lambda *a, **k: None)


def _sig():
    return {"ticker": "2330.TW", "name": "台積電", "direction": "buy", "score": 85}


def test_push_signal_any_ok_true_when_admin_ok(monkeypatch):
    _patch_push(monkeypatch, send_ok=True, broadcast_n=0, admin=("A1",))
    out = tb.push_signal(_sig())
    assert out["any_ok"] is True and out["admin_ok"] == 1


def test_push_signal_any_ok_true_when_broadcast_ok(monkeypatch):
    import config
    monkeypatch.setattr(config, "TELEGRAM_OWNER_ONLY", False)    # 開放訂閱時的對帳；預設只給站主
    _patch_push(monkeypatch, send_ok=False, broadcast_n=3, admin=())
    out = tb.push_signal(_sig())
    assert out["any_ok"] is True and out["free_ok"] is True


def test_push_signal_any_ok_false_when_all_fail(monkeypatch):
    _patch_push(monkeypatch, send_ok=False, broadcast_n=0, admin=("A1",))
    out = tb.push_signal(_sig())
    assert out["any_ok"] is False and out["admin_ok"] == 0


# ── mark_delivered 只在真送達時標記 ──
def _insert_sent(store, ticker):
    shadow.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_signals WHERE ticker=?", (ticker,))
        conn.execute(
            "INSERT INTO shadow_signals (bar_date,ticker,kind,direction,score,entry,stop,"
            "status,sent,delivered,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("2026-11-06", ticker, "candidate", "buy", 85, 600, 570, "pending", 1, 0, "2026-11-06T00:00:00"))


def _row(store, ticker):
    with store._conn() as conn:
        return dict(conn.execute("SELECT * FROM shadow_signals WHERE ticker=?", (ticker,)).fetchone())


def test_mark_delivered_sets_only_confirmed():
    from state_store import store
    _insert_sent(store, "DLV_OK.TW")
    _insert_sent(store, "DLV_FAIL.TW")
    shadow.mark_delivered({"DLV_OK.TW": True, "DLV_FAIL.TW": False})
    ok, fail = _row(store, "DLV_OK.TW"), _row(store, "DLV_FAIL.TW")
    # 兩者 sent 都=1（都排入推播），但只有真送達的 delivered=1
    assert ok["sent"] == 1 and ok["delivered"] == 1 and ok["delivered_at"]
    assert fail["sent"] == 1 and fail["delivered"] == 0 and not fail["delivered_at"]


def test_sent_not_equal_delivered_is_queryable():
    """核心：能查出『排了推播但 Telegram 沒收下』的訊號。"""
    from state_store import store
    _insert_sent(store, "QRY1.TW")      # sent=1, delivered=0（未送達）
    _insert_sent(store, "QRY2.TW")
    shadow.mark_delivered({"QRY2.TW": True})
    with store._conn() as conn:
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM shadow_signals WHERE sent=1 AND (delivered IS NULL OR delivered=0) "
            "AND ticker IN ('QRY1.TW','QRY2.TW')").fetchone()
    assert dict(n)["n"] == 1             # 只有 QRY1 未送達


def test_overview_reports_delivery_stats():
    """overview() 回報送達對帳：sent/delivered/rate，供後台 KPI 顯示。"""
    import shadow
    from state_store import store
    shadow.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_signals WHERE ticker IN ('OVD1.TW','OVD2.TW','OVD3.TW')")
        for tk, sent, deliv in (("OVD1.TW", 1, 1), ("OVD2.TW", 1, 0), ("OVD3.TW", 1, 1)):
            conn.execute("INSERT INTO shadow_signals (bar_date,ticker,kind,direction,score,entry,stop,"
                         "status,sent,delivered,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         ("2026-11-06", tk, "candidate", "buy", 80, 600, 570, "pending", sent, deliv,
                          "2026-11-06T00:00:00"))
    ov = shadow.overview()
    assert "delivery" in ov
    assert ov["delivery"]["sent"] >= 3 and ov["delivery"]["delivered"] >= 2
    assert ov["delivery"]["rate"] is not None


def test_insert_stamps_feature_schema_version():
    """P0-3：候選寫入時標記 feature schema 版本；overview 回報版本分布。"""
    import shadow
    from state_store import store
    shadow.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_signals WHERE ticker='FSV1.TW'")
    row = {"bar_date": "2026-11-08", "ticker": "FSV1.TW", "code": "FSV1", "name": "測試",
           "kind": "candidate", "direction": "buy", "score": 80, "entry": 100.0, "stop": 95.0,
           "tp1": 105.0, "tp2": 110.0, "tp3": 115.0, "size_cat": "中型股", "sector": "其他",
           "features": {"adx_value": 30}, "created_at": "2026-11-08T00:00:00"}
    shadow._insert([row])
    with store._conn() as conn:
        r = conn.execute("SELECT feat_schema_ver FROM shadow_signals WHERE ticker='FSV1.TW'").fetchone()
    assert dict(r)["feat_schema_ver"] == shadow.FEATURE_SCHEMA_VERSION
    ov = shadow.overview()
    assert ov["feature_schema"]["current"] == shadow.FEATURE_SCHEMA_VERSION
    assert any(d["ver"] == shadow.FEATURE_SCHEMA_VERSION for d in ov["feature_schema"]["dist"])
