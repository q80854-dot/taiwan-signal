"""2026-12-22 OWNER-1222-SCANNER-FLAGS（站主 12/22 核准決策項 2）：scanner.py 的推播旗標。

只改旗標，不動選股、評分、門檻、風控、strategy_version._TRACKED（config_hash 維持 f233cd85a876）。

① `_push_signals`（16:30）與 `_push_premarket`（08:20 定案、08:55 備援、18:30／22:00／06:00 補發）呼叫
   shadow.mark_delivered 時帶上本次掃描的資料日（self._exp_bar_date，與同一場次 mark_sent 用的是同一個值），
   不再標到同一檔更早的舊列。16:30／18:30 時當天還沒有候選列（22:00 才寫入），這時不標任何列，
   由 22:00 的 shadow.backfill_session_marks 依同一資料日補標。
② 08:20 定案續做（resume）不會重新掃描，self._exp_bar_date 可能是重啟後的 None 或更早掃描留下的值；
   續做改用 _expected_bar_date() 依同一規則重算（續做只在 08:55～開盤前的定案時窗內執行，
   與原本 08:20 掃描算出的資料日相同）。
③ mark_sent 的位置不改：sent=1 在學習報告（learning.build_report 的「實際發出」組）、候選漏斗
   （shadow.cohort_report）與研究腳本中被當成「正式發出的訊號」，含依通知偏好沒有逐檔推播的正式訊號。

測試不打外部網路（雲端沙箱連不到 MIS）；資料一律用 2031 年日期，與共用 sqlite 的其他測試資料隔開。
"""
import os

import scanner as scanner_mod
import shadow
from scanner import TWScanEngine
from state_store import store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_OLD, _DAY = "2031-04-01", "2031-04-02"


def _clear(*tickers):
    shadow.ensure_table()
    with store._conn() as conn:
        for t in tickers:
            conn.execute("DELETE FROM shadow_signals WHERE ticker=?", (t,))


def _row(ticker, bar_date, sent=1, delivered=0):
    shadow.ensure_table()
    with store._conn() as conn:
        conn.execute("INSERT INTO shadow_signals (bar_date,ticker,kind,direction,score,entry,stop,status,sent,delivered,"
                     "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (bar_date, ticker, "candidate", "buy", 80, 100, 95, "pending", sent, delivered,
                      "2031-04-01T00:00:00"))


def _delivered(ticker, bar_date):
    with store._conn() as conn:
        r = conn.execute("SELECT delivered FROM shadow_signals WHERE ticker=? AND bar_date=?", (ticker, bar_date)).fetchone()
    return None if r is None else dict(r)["delivered"]


def _engine(monkeypatch, captured=None):
    """推播相關外部呼叫全部換成假物件；captured 有給時攔下 mark_delivered 的參數，否則用真的 mark_delivered（寫 sqlite）。"""
    import telegram_bot as tb
    monkeypatch.setattr(tb, "push_signal", lambda s, **k: {"any_ok": True})
    monkeypatch.setattr(tb, "send_daily_report", lambda *a, **k: None)
    monkeypatch.setattr(tb, "send_alert", lambda *a, **k: True)
    monkeypatch.setattr(tb, "pref_skipped_among", lambda tickers: set())
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: d)
    monkeypatch.setattr(store, "set_meta", lambda *a, **k: True)
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    if captured is not None:
        monkeypatch.setattr(shadow, "mark_delivered",
                            lambda d, bar_date=None: captured.append((dict(d), bar_date)))
    eng = TWScanEngine()
    monkeypatch.setattr(eng, "_apply_notify_prefs", lambda s: s)
    monkeypatch.setattr(eng, "_session_note_delivered", lambda d: None)
    monkeypatch.setattr(eng, "_occurrence", lambda slot: f"{_DAY}:{slot}")
    return eng


def _sig(t):
    return {"ticker": t, "code": t.split(".")[0], "name": "測試", "direction": "buy"}


# ① 16:30 _push_signals：帶本次掃描的資料日
def test_push_signals_passes_scan_bar_date(monkeypatch):
    got = []
    eng = _engine(monkeypatch, got)
    eng._exp_bar_date = _DAY
    eng._push_signals([_sig("E22PS.TW")], {}, {"scanned": 1})
    assert got == [({"E22PS.TW": True}, _DAY)]


# ① 同上，寫進 sqlite：當天沒有候選列時，不可把更早一天的舊列標成已送達
def test_push_signals_does_not_mark_older_row(monkeypatch):
    _clear("E22OLD.TW")
    _row("E22OLD.TW", _OLD)                          # 前一天推過、還沒確認送達的舊列
    eng = _engine(monkeypatch)
    eng._exp_bar_date = _DAY
    eng._push_signals([_sig("E22OLD.TW")], {}, {"scanned": 1})
    assert _delivered("E22OLD.TW", _OLD) == 0        # 修正前：標到這一列（delivered=1）
    _row("E22OLD.TW", _DAY)                          # 同一資料日有候選列時照常標
    eng._push_signals([_sig("E22OLD.TW")], {}, {"scanned": 1})
    assert _delivered("E22OLD.TW", _DAY) == 1 and _delivered("E22OLD.TW", _OLD) == 0
    _clear("E22OLD.TW")


# ① 08:20 定案／08:55 備援／補發時段 _push_premarket：帶本次掃描的資料日
def test_push_premarket_passes_scan_bar_date(monkeypatch):
    got = []
    eng = _engine(monkeypatch, got)
    eng._exp_bar_date = _DAY
    st = eng._push_premarket([_sig("E22PM.TW")], {"scanned": 1}, slot="0820")
    assert st == "sent"
    assert got == [({"E22PM.TW": True}, _DAY)]


# ② 續做：不用可能過期的 self._exp_bar_date，改依同一規則重算這個定案的資料日
def test_push_premarket_resume_recomputes_bar_date(monkeypatch):
    import delivery
    got = []
    eng = _engine(monkeypatch, got)
    eng._exp_bar_date = "2031-01-01"                 # 更早掃描留下的值（或重啟後的 None）
    monkeypatch.setattr(eng, "_expected_bar_date", lambda: _DAY)
    monkeypatch.setattr(delivery, "planned_subjects", lambda occ, kind: set())
    st = eng._push_premarket([_sig("E22RS.TW")], {}, slot="0820", resume=True)
    assert st == "sent"
    assert got == [({"E22RS.TW": True}, _DAY)]


# ② 續做且無法判定資料日（_STALE_UNKNOWN）→ shadow 端視為未指定，沿用舊行為，不丟例外
def test_push_premarket_resume_unknown_bar_date_falls_back(monkeypatch):
    import delivery
    _clear("E22UK.TW")
    _row("E22UK.TW", _OLD)
    eng = _engine(monkeypatch)
    monkeypatch.setattr(eng, "_expected_bar_date", lambda: TWScanEngine._STALE_UNKNOWN)
    monkeypatch.setattr(delivery, "planned_subjects", lambda occ, kind: set())
    assert eng._push_premarket([_sig("E22UK.TW")], {}, slot="0820", resume=True) == "sent"
    assert _delivered("E22UK.TW", _OLD) == 1
    _clear("E22UK.TW")


# ③ sent 的語義護欄：mark_sent 仍標「全部正式訊號」（在通知偏好過濾之前），因為 sent=1 被當成「實際發出」
def test_mark_sent_still_marks_all_final_signals_before_notify_prefs():
    src = open(scanner_mod.__file__, encoding="utf-8").read()
    main = src[src.index("def _run_daily_scan_impl"):src.index("def run_consensus_fallback")]
    assert "shadow.mark_sent([x.get(\"ticker\") for x in final_signals], bar_date=self._exp_bar_date)" in main
    assert main.index("shadow.mark_sent(") < main.index("self._push_signals(final_signals")
    fb = src[src.index("def run_consensus_fallback"):src.index("def _consensus_resume")]
    assert "shadow.mark_sent([x.get(\"ticker\") for x in final], bar_date=self._exp_bar_date)" in fb
    learning_src = open(os.path.join(ROOT, "learning.py"), encoding="utf-8").read()
    assert '"實際發出": _stats(sent)' in learning_src and 'sent = [r for r in cc if r.get("sent")]' in learning_src
