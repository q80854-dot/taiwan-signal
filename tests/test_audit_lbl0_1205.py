"""2026-12-05 全系統稽核第 0 批「站主頁標示」：只改標示與失敗狀態，不改任何計算與策略。
- F-08①：回測設定卡如實揭露與正式選股的差異，不再寫「系統實際使用的參數」、不寫死 50 檔
- F-09①：無法定義的績效指標另列名單，畫面顯示「—」；數值本身不變
- F-10①：資料新鮮度頁的檢查頻率與實際排程一致，不把「尚未更新」一律歸因官方
- NEW-09：組合級回測的風險上限標成實際使用的未平倉風險上限；夏普評等、台北時間、占帳戶比例
- UI-07：績效頁讀取失敗顯示「讀取失敗」，不顯示 0"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import re
import time
import uuid

import backtester
import members
import app as app_module

SRC = open("templates/dashboard.html", encoding="utf-8").read()


def _b7_src():
    i = SRC.index("function b7Draw(){")
    return SRC[i:SRC.index("\n}\n", i)]


# 2026-12-06 F-09②：年化改依實際日期跨度，測試改為帶日期（樣本期間 ≥ 20 個交易日）
_D3 = ["2026-09-01", "2026-09-21", "2026-10-12"]
_D4 = ["2026-09-01", "2026-09-21", "2026-10-12", "2026-11-02"]
_D5 = _D4 + ["2026-11-23"]


def test_undefined_metrics_listed_without_changing_values():
    flat = backtester.calc_performance_metrics([100.0, 100.0, 100.0], [], dates=_D3)
    assert flat["sharpe"] == 0 and flat["calmar"] == 0
    assert set(flat["undefined"]) == {"sharpe", "calmar"}
    ok = backtester.calc_performance_metrics([100.0, 103.0, 99.0, 106.0],
                                             [{"pnl_twd": 30}, {"pnl_twd": -40}, {"pnl_twd": 70}], dates=_D4)
    assert ok["undefined"] == [] and ok["sharpe"] != 0
    assert backtester._undefined_metrics({"valid": False}) == ["sharpe", "max_drawdown", "calmar", "annual_return"]
    assert backtester._undefined_metrics(ok) == []


def test_backtest_config_reports_open_risk_cap(monkeypatch):
    import risk_manager
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "owner-lbl0@example.com")     # 不依賴預設站主名單
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    c = app_module.app.test_client()
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, "owner-lbl0@example.com", "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    r = c.get("/api/backtest/config")
    assert r.status_code == 200
    j = r.get_json()
    assert j["open_risk_cap_pct"] == round(risk_manager.open_risk_cap() * 100, 2)
    assert j["portfolio_risk_pct"] == risk_manager.risk_basis()["portfolio_hard_cap_pct"]   # 既有欄位不變


def test_backtest_card_labels():
    b7 = _b7_src()
    assert "系統實際使用的參數" not in b7 and "與正式選股的差異" in b7
    assert "評等：報酬" not in b7 and "夏普評等" in b7
    assert "（UTC）" not in b7 and "b7Tpe(d.completed_at)" in b7 and "（台北）" in b7
    assert "c.open_risk_cap_pct" in b7 and "'組合風險上限',v5FP(c.portfolio_risk_pct" not in b7
    assert "每筆期望值（近 30 筆）" in b7 and "undefined_metrics" in b7
    assert "((d.n_wins||0)+(d.n_losses||0))?v5FP(d.win_rate,1):'—'" in b7     # 勝率依該結果自己的分母
    assert "正式做多門檻較高" not in b7 and "組合級回測才採分批出場" in b7
    assert "顯示 50 檔" not in SRC


def test_freshness_copy_matches_schedule():
    src = app_source()
    assert re.search(r'job_freshness_poll, CronTrigger\(hour="14-23", minute="\*/5", day_of_week="mon-fri"', src)
    assert re.search(r'job_freshness_poll, CronTrigger\(hour="0-13", minute="\*/20", second=30, day_of_week="mon-sat"', src)
    assert "每 3 分鐘自動檢查" not in SRC
    assert "平日 14:00～24:00 每 5 分鐘、0:00～14:00 每 20 分鐘（週六上午也會補查週五深夜才公布的資料，週日不排程）" in SRC
    assert "不是資料算錯" not in SRC and "也可能是抓取暫時失敗" in SRC
    assert "今天若是交易日且已過官方公布時間" in SRC and "分頁在前景時每分鐘確認一次" in SRC


def test_performance_page_shows_load_failure():
    assert "_x9.pf=(!pf||pf.load_failed)?{_loadFailed:true}:pf" in SRC and "_x9.pf=pf||{};" not in SRC
    j = SRC.index("function hi9Draw(){")
    assert "_x9.pf._loadFailed" in SRC[j:j + 500]                               # 交易紀錄頁也不顯示成空清單
    i = SRC.index("function p9Draw(){")
    assert "_x9.pf._loadFailed" in SRC[i:i + 600] and "績效資料讀取失敗" in SRC[i:i + 600]


def test_sharpe_flag_matches_original_branches():
    """標記只在原公式走「無法計算 → 0」那條分支時出現。"""
    one = backtester.calc_performance_metrics([100.0, 101.0], [], dates=["2026-09-01", "2026-11-02"])   # 只有一個報酬點
    flat = backtester.calc_performance_metrics([100.0, 100.0, 100.0], [], dates=_D3)    # 標準差 0
    real = backtester.calc_performance_metrics([100.0, 102.0, 101.0, 105.0, 104.0], [], dates=_D5)
    assert "sharpe" in one["undefined"] and one["sharpe"] == 0
    assert "sharpe" in flat["undefined"] and flat["sharpe"] == 0
    assert "sharpe" not in real["undefined"] and real["sharpe"] != 0


def test_performance_db_error_carries_neutral_flag(monkeypatch):
    """資料庫讀取失敗時，績效回應帶 load_failed（前端不讀 *_error 欄位）。"""
    from state_store import store
    monkeypatch.setattr(store, "_conn", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    out = store.get_performance_summary()
    assert out.get("load_failed") is True and out.get("total") == 0


def test_backtest_texts_do_not_hardcode_fifty():
    src = app_source()
    assert "（50檔）" not in src


def test_failed_performance_not_cached(monkeypatch):
    """績效讀取失敗：伺服器快取與前端快取都不保留，交易紀錄頁下次進入會重抓。"""
    from state_store import store
    calls = {"n": 0}

    def _fail():
        calls["n"] += 1
        return {"total": 0, "load_failed": True}
    monkeypatch.setattr(store, "get_performance_summary", _fail)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "owner-lbl0@example.com")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    c = app_module.app.test_client()
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, "owner-lbl0@example.com", "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    assert c.get("/api/performance").get_json()["load_failed"] is True
    c.get("/api/performance")
    assert calls["n"] == 2                                   # 第二次仍重新讀取，沒有吃到快取
    assert "if(!(j&&(j.load_failed||j.equity_curve_basis==='unavailable'))){_x6.c[u]=j;_x6.t[u]=n;}return j;" in SRC   # 共用快取（今日訊號、持倉頁也會讀）不存失敗結果
    j = SRC.index("function hi9Draw(){")
    assert "_x9.pf=null;return;}" in SRC[j:j + 600]
    assert "只重抓還沒更新或還沒有資料的項目" not in SRC and "部分資料會在公布前提前試抓" in SRC
