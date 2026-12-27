"""2026-12-21 外部審查 E11／R01：推播確認率的統計口徑。

原本學習頁的「可對帳推播確認率」用 shadow_signals 的 delivered 旗標算（sent=1 且 delivered=0＝未確認），
但 delivered=0 混了：依通知偏好本來就不推、只送站主模式下非自選股沒有收件人、讀不到略過清單、
mark_delivered 沒指定資料日標錯列，只有一部分是真的沒送到。修正：
  · 主 KPI 改用投遞帳本 notification_deliveries（逐收件人的 Telegram 結果）：
    接受率＝accepted÷(accepted+unknown+rejected)，pending 另列，分母為 0 回 None（畫面顯示「—」）。
  · 舊口徑（影子表旗標）保留但改名，並對照帳本分類：帳本沒有對應列＝未排入推播；帳本 accepted＝旗標漏標。
  · mark_delivered 可指定 bar_date，只標同一資料日的列。
測試資料一律用 2031 年的日期，與其他測試留在共用 sqlite 的資料隔開。
"""
import os

import delivery
import shadow
from state_store import store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _clear_shadow(*tickers):
    shadow.ensure_table()
    with store._conn() as conn:
        for t in tickers:
            conn.execute("DELETE FROM shadow_signals WHERE ticker=?", (t,))


def _shadow_row(ticker, bar_date, sent=1, delivered=0, direction="buy"):
    shadow.ensure_table()
    with store._conn() as conn:
        conn.execute("INSERT INTO shadow_signals (bar_date,ticker,kind,direction,score,entry,stop,status,sent,delivered,"
                     "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (bar_date, ticker, "candidate", direction, 80, 100, 95, "pending", sent, delivered,
                      "2031-03-01T00:00:00"))


def _ledger_row(occ, subject, recipient, status, kind="signal"):
    delivery.ensure_table()
    delivery.plan(occ, kind, subject, "內容", [{"recipient_key": recipient, "roles": ["owner"]}])
    with store._conn() as conn:
        conn.execute("UPDATE notification_deliveries SET status=? WHERE occurrence_key=? AND message_kind=? "
                     "AND subject_key=? AND recipient_key=?", (status, occ, kind, subject, recipient))


def _clear_ledger(prefix="2031-"):
    delivery.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries WHERE substr(occurrence_key,1,5)=?", (prefix,))


def _classes(since="2031-03-01"):
    rec = shadow.ledger_reconcile(since=since)
    return {(r["ticker"], r["bar_date"]): r["class"] for r in rec["rows"]}, rec


# ① sent=1、delivered=0、帳本無對應列 → 歸「未排入推播」，不是「可能未送達」
def test_unflagged_without_ledger_row_is_not_planned():
    _clear_shadow("E11NP.TW", "E11ACC.TW", "E11UNK.TW", "E11REJ.TW", "E11PEN.TW")
    _clear_ledger()
    # 帳本要先有其他列（帳本已啟用），否則所有列都會歸「帳本啟用前」
    _ledger_row("2031-03-04:close", "OTHER.TW:buy", "111", "accepted")
    _shadow_row("E11NP.TW", "2031-03-03")
    cls, rec = _classes()
    assert cls[("E11NP.TW", "2031-03-03")] == "not_planned"
    assert rec["counts"]["not_planned"] >= 1
    assert "not_planned" in shadow.LEDGER_CLASS_LABELS and "未排入" in shadow.LEDGER_CLASS_LABELS["not_planned"]


def test_unflagged_rows_follow_ledger_status():
    _clear_shadow("E11NP.TW", "E11ACC.TW", "E11UNK.TW", "E11REJ.TW", "E11PEN.TW")
    _clear_ledger()
    _shadow_row("E11ACC.TW", "2031-03-03")
    _shadow_row("E11UNK.TW", "2031-03-03")
    _shadow_row("E11REJ.TW", "2031-03-03", direction="sell")
    _shadow_row("E11PEN.TW", "2031-03-03")
    # 資料日 03-03（週一）→ 進場日 03-04 的場次
    _ledger_row("2031-03-04:close", "E11ACC.TW:buy", "111", "accepted")
    _ledger_row("2031-03-04:close", "E11UNK.TW:buy", "111", "unknown")
    _ledger_row("2031-03-04:close", "E11REJ.TW:sell", "111", "rejected")
    _ledger_row("2031-03-04:close", "E11PEN.TW:buy", "111", "retryable")
    cls, _ = _classes()
    assert cls[("E11ACC.TW", "2031-03-03")] == "ledger_accepted"       # 已送達但旗標漏標
    assert cls[("E11UNK.TW", "2031-03-03")] == "ledger_unknown"
    assert cls[("E11REJ.TW", "2031-03-03")] == "ledger_rejected"
    assert cls[("E11PEN.TW", "2031-03-03")] == "ledger_pending"


def test_ledger_row_of_later_session_does_not_match_older_flag():
    """同一檔下一個資料日又推了一次：前一天沒排入的列不可被下一場次的帳本列對上。"""
    _clear_shadow("E11NX.TW")
    _clear_ledger()
    _ledger_row("2031-03-04:close", "OTHER.TW:buy", "111", "accepted")     # 帳本當時已啟用
    _shadow_row("E11NX.TW", "2031-03-03")                    # 03-03 這天依偏好沒推
    _shadow_row("E11NX.TW", "2031-03-04", delivered=1)       # 03-04 真的推了（進場日 03-05）
    _ledger_row("2031-03-05:close", "E11NX.TW:buy", "111", "accepted")
    cls, _ = _classes()
    assert cls[("E11NX.TW", "2031-03-03")] == "not_planned"


def test_alert_text_follows_classification():
    msg = shadow._delivery_alert(3, {"not_planned": 2, "ledger_accepted": 1, "ledger_unknown": 0,
                                     "ledger_rejected": 0, "ledger_pending": 0, "pre_ledger": 0}, 0)
    assert msg and "可能實際未送達" not in msg and "未排入推播" in msg and "旗標漏標" in msg
    # 只有未排入推播（偏好過濾等）：不是系統異常，不發告警
    assert shadow._delivery_alert(2, {"not_planned": 2}, 0) is None
    # 帳本讀不到：照實說無法判斷，不說未送達
    msg = shadow._delivery_alert(2, None, 0)
    assert msg and "無法判斷" in msg and "可能實際未送達" not in msg
    msg = shadow._delivery_alert(1, {"ledger_unknown": 1}, 0)
    assert "結果不明" in msg and "確認" in msg


# ② 帳本 accepted 2、unknown 1、pending 1 → 接受率 2/3、pending=1
def test_ledger_summary_accept_rate_and_pending():
    _clear_ledger()
    _ledger_row("2031-03-05:close", "LS1.TW:buy", "111", "accepted")
    _ledger_row("2031-03-05:close", "LS2.TW:buy", "111", "accepted")
    _ledger_row("2031-03-05:close", "LS3.TW:buy", "111", "unknown")
    _ledger_row("2031-03-05:close", "LS4.TW:buy", "111", "pending")
    _ledger_row("2031-03-05:premarket", "rule:v1:p1of1", "111", "rejected", kind="report_premarket")   # 報告列不算
    s = delivery.ledger_summary(category="signal", since="2031-03-01", until="2031-03-31")
    assert (s["accepted"], s["unknown"], s["rejected"], s["pending"]) == (2, 1, 0, 1)
    assert s["denominator"] == 3
    assert s["accept_rate"] == round(2 / 3 * 100, 1)
    assert "不等於" in s["note"] and "已讀" in s["note"]
    # 時間窗外：沒有分母 → None（畫面顯示「—」，不當成 0% 或 100%）
    e = delivery.ledger_summary(category="signal", since="2031-04-01", until="2031-04-30")
    assert e["denominator"] == 0 and e["accept_rate"] is None


def test_ledger_summary_counts_accepted_resend_once():
    _clear_ledger()
    _ledger_row("2031-03-06:close", "RS1.TW:buy", "111", "unknown")
    with store._conn() as conn:
        rid = dict(conn.execute("SELECT id FROM notification_deliveries WHERE occurrence_key='2031-03-06:close' "
                                "AND subject_key='RS1.TW:buy'").fetchone())["id"]
    delivery.plan("2031-03-06:close", "signal", "RS1.TW:buy#resend1", "內容",
                  [{"recipient_key": "111", "roles": ["owner"]}], resend_of=rid)
    with store._conn() as conn:
        conn.execute("UPDATE notification_deliveries SET status='accepted' WHERE subject_key='RS1.TW:buy#resend1'")
    s = delivery.ledger_summary(category="signal", since="2031-03-06", until="2031-03-06")
    assert (s["accepted"], s["unknown"], s["denominator"]) == (1, 0, 1) and s["resolved_by_resend"] == 1


# ③ 只有前一天的列時 mark_delivered({'X': True}, bar_date=今天) → 舊列維持 0
def test_mark_delivered_with_bar_date_only_marks_same_day():
    _clear_shadow("E11BD.TW")
    _shadow_row("E11BD.TW", "2031-03-03")
    shadow.mark_delivered({"E11BD.TW": True}, bar_date="2031-03-04")
    with store._conn() as conn:
        d = dict(conn.execute("SELECT delivered FROM shadow_signals WHERE ticker='E11BD.TW'").fetchone())["delivered"]
    assert d == 0
    shadow.mark_delivered({"E11BD.TW": True}, bar_date="2031-03-03")
    with store._conn() as conn:
        d = dict(conn.execute("SELECT delivered FROM shadow_signals WHERE ticker='E11BD.TW'").fetchone())["delivered"]
    assert d == 1
    _clear_shadow("E11BD.TW")


def test_mark_delivered_without_bar_date_keeps_old_behaviour():
    _clear_shadow("E11OLD.TW")
    _shadow_row("E11OLD.TW", "2031-03-03")
    shadow.mark_delivered({"E11OLD.TW": True})            # scanner 現有呼叫：不帶 bar_date
    with store._conn() as conn:
        d = dict(conn.execute("SELECT delivered FROM shadow_signals WHERE ticker='E11OLD.TW'").fetchone())["delivered"]
    assert d == 1
    _clear_shadow("E11OLD.TW")


def test_backfill_session_marks_passes_bar_date(monkeypatch):
    got = {}
    monkeypatch.setattr(shadow, "mark_sent", lambda tks, bar_date=None: got.update(sent=bar_date))
    monkeypatch.setattr(shadow, "mark_delivered", lambda d, bar_date=None: got.update(deliv=bar_date))
    shadow.backfill_session_marks(["X.TW"], "2031-03-03", {"X.TW": True})
    assert got == {"sent": "2031-03-03", "deliv": "2031-03-03"}


def test_overview_main_kpi_uses_ledger_and_keeps_legacy_flag():
    ov = shadow.overview()
    dv = ov["delivery"]
    assert "ledger" in dv and "flag_breakdown" in dv
    assert "影子表旗標" in dv["flag_label"]
    assert "confirmed_rate" in dv                         # 舊口徑數字保留（相容）
    assert not any("可能實際未送達" in a for a in ov["alerts"])


def test_admin_deliveries_returns_ledger_summary():
    import app as app_module
    _clear_ledger()
    _ledger_row("2031-03-07:close", "AD1.TW:buy", "111", "accepted")
    with app_module.app.test_request_context("/api/admin/deliveries?since=2031-03-07&until=2031-03-07"):
        j = app_module.api_admin_deliveries().get_json()
    s = j["ledger_summary"]
    assert s["accepted"] == 1 and s["denominator"] == 1 and s["accept_rate"] == 100.0
    assert s["since"] == "2031-03-07"


def test_learning_kpi_shows_ledger_basis():
    src = open(os.path.join(ROOT, "templates", "dashboard", "39-learning-positions.js"), encoding="utf-8").read()
    seg = src[src.index("function adRenderProgress"):][:6000]
    assert "ledger" in seg and "平台接受不等於已讀" in seg and "影子表旗標" in seg
