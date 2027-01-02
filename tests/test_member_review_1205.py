"""2026-12-05 週六會員視角審查（Codex＋Claude 隱私代理，查證後修正）：
① 會員看不到股數時，持倉／風險頁金額顯示 —，不顯示 0；② 自選股搜尋打字後馬上按 Enter 不會加到上一個關鍵字的股票；
③ 刪除提醒／移除自選股失敗不說成功；④ 系統內部狀態（定案沒完成、風控讀取失敗、例外原文）對會員改中性說法。"""
import json
import os
import re
import shutil
import subprocess

import pytest

import members

_HTML = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")


def _src():
    return open(_HTML, encoding="utf-8").read()


def _fn(src, name):
    i = src.index(f"function {name}(")
    return src[i:src.index("\n}", i) + 2]


@pytest.mark.skipif(not shutil.which("node"), reason="需要 Node.js")
def test_x8sh_keeps_missing_shares_missing():
    line = next(l for l in _src().splitlines() if l.startswith("function x8Sh("))
    js = line + "\nconsole.log(JSON.stringify([x8Sh({}),x8Sh({shares:1000}),x8Sh({suggested_shares:0}),x8Sh({shares:-5})]));"
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [None, 1000, 0, 0]


def test_positions_and_risk_pages_do_not_multiply_hidden_shares():
    s = _src()
    h8 = _fn(s, "h8Draw")
    assert "hid=op.some(p=>sh(p)==null)" in h8 and "sum=f=>hid?null:op.reduce(f,0)" in h8
    assert "const pl=sh(p)==null||p.last==null?null:" in h8      # 12/05 NEW-08：取不到現價也是 —
    assert "curRisk!=null?v5F(curRisk,0)+' 元':'—'" in h8
    rk = s[s.index("async function rk9Load("):s.index("// ---------- 停損分析")]
    assert "hidR=risk.some(x=>x.r==null)" in rk and "hidR?'依持倉檔數':'依停損風險金額'" in rk
    assert "rp=bal&&cur!=null?cur/bal*100:null" in rk
    # 會員看不到建議股數時不寫「建議 0 股」
    assert "suggested_shares||0).toLocaleString" not in s


def test_watch_search_enter_uses_results_for_current_query():
    s = _src()
    en = _fn(s, "mwEnter")
    assert en.startswith("function mwEnter(") and "async function mwEnter(" in s
    assert "if(_mw.resQ!==q||!_mw.res){" in en and "Array.isArray(d.items)" in en
    assert "_mw.res=null;_mw.resQ=null;" in s           # 清除搜尋也重設
    assert ".value||'').trim()!==q||_mw.grp!==g0)return;" in en   # 查詢途中輸入框或清單改了就不動作
    se = _fn(s, "mwSearch")
    assert "_mw.res=d.items;_mw.resQ=q;" in se and "_mw.resQ=null" in se and "rr.ok" in se
    assert "toast('搜尋失敗" in se                                  # 搜尋失敗不說成「查無符合」


def test_delete_actions_check_server_result():
    s = _src()
    for name, ok in (("mwAlertDelete", "已移除提醒"), ("myAlertDel", "已刪除提醒")):
        f = _fn(s, name)
        assert f"r.ok?maUndo('{ok}'" in f
    assert "ok=r.ok;if(!ok)toast('移除失敗" in _fn(s, "mwRemove")


def test_member_today_final_is_neutral():
    out = members._strip_internal({"today_final": {"date": "2026-12-07", "state": "missing"}})
    assert out["today_final"] == {"date": "2026-12-07", "state": "none"}
    assert "today_final" not in members._strip_internal({"today_final": {"state": "unknown"}})
    done = members._strip_internal({"today_final": {"state": "done", "sent": 2, "mode": "fallback_0855", "at": "x"}})
    assert done["today_final"] == {"state": "done", "sent": 2, "at": "x"}
    s = _src()
    assert "_tf.state==='none'?'今日沒有正式訊號'" in s and "none:['muted','今日沒有正式訊號']" in s


def test_member_system_status_text_is_neutral():
    ss = {"env_status": "大盤資料異常", "category_advice": {"ETF": "🔴 風控狀態讀取失敗，暫停判斷",
                                                          "半導體業": "⚠️ 謹慎（VIX 資料缺漏，熔斷判斷不完整）",
                                                          "航運業": "✅ 適合交易"}, "env_score": None}
    out = members._strip_internal({"system_status": ss})["system_status"]
    assert out["env_status"] == "大盤資料暫缺"
    assert out["category_advice"] == {"ETF": "⚠️ 大盤資料暫缺，暫不判斷", "半導體業": "⚠️ 謹慎（部分市場資料暫缺）", "航運業": "✅ 適合交易"}
    assert ss["env_status"] == "大盤資料異常"                     # 不改到原物件（站主的快取內容）
    # 對照：risk_manager 實際會產生的文字都有對應
    src = open(os.path.join(os.path.dirname(_HTML), "..", "risk_manager.py"), encoding="utf-8").read()
    for k in members._MEMBER_STATUS_TEXT:
        assert k in src, k


def test_nested_error_strings_are_generic_for_members():
    d = {"flags": {"error": "HTTPSConnectionPool(host='x'): timeout"}, "revenue_status": {"error": "boom"},
         "ok": {"error": True}}
    out = members._strip_internal(d)
    assert out["flags"]["error"] == members._GENERIC_ERR and out["revenue_status"]["error"] == members._GENERIC_ERR
    assert out["ok"]["error"] is True


def test_position_view_error_is_generic():
    import inspect
    import app as app_module
    src = inspect.getsource(app_module._position_view)
    assert 'out["error"] = str(e)' not in src and "部位即時計算暫時失敗" in src
    assert re.search(r"logger\.warning\(f\"_position_view", src)


def test_entry_day_text_follows_target_session():
    s = _src()
    assert "最早於進場日 ${v5E(String(s.target_session).replace(/-/g,'/'))} 開盤成交" in s


def test_manage_alerts_switches_to_feed_on_narrow_screens():
    assert "wlxFeedTab('alert');wlxTab('feed');" in _src()


def test_prefs_load_failure_is_not_shown_as_synced():
    s = _src()
    assert "else{this._loaded=true;this.loadErr=true;try{if(window._curPage==='settings')stRender();}" in s
    assert "MyPrefs.loadErr?'帳號設定暫時無法讀取，目前使用這台瀏覽器的設定':'已同步到你的帳號'" in s


def test_overview_watch_cards_refetch_after_change_or_failure():
    s = _src()
    assert "if(_v4o.loaded&&(_v4o.wlDirty||_v4o.wlErr))v4oWatch();" in s
    w = _fn(s, "v4oWatch")
    assert "_v4o.wlDirty=false;" in w and "if(!r.ok)throw" in w and "_v4o.wlErr=true;" in w and "60e3" in w
    for name in ("mwAdd", "mwRemove", "mwDelGroup", "toggleMyStar"):
        assert "_v4o.wlDirty=true" in _fn(s, name), name
    # 已登入會員遇到 503 不退回站主端點（會拿到 403 被誤判成「請登入」）
    assert "if(r.status===503)r=await fetch('/api/watchlist/" not in s
    assert s.count("if(r.status===503&&!(window._me&&_me.user))r=await fetch('/api/watchlist/") == 3      # 總覽、自選股動態、比較頁（12/28）；三處都先擋掉已登入會員


def test_owner_view_unchanged_and_allocation_card_hidden_for_members():
    s = _src()
    h8 = _fn(s, "h8Draw")
    assert "sh=p=>{const v=x8Sh(p);return v==null&&own?0:v;}" in h8           # 站主照舊當 0
    assert "v:hid?1:(p.last??p.entry)*sh(p),amt:hid||p.last==null?null:" in h8 and "hid?'依持倉檔數':(pm?'依市值（缺現價的部位以進場價估算占比）':'依市值')" in h8
    rk = s[s.index("async function rk9Load("):s.index("// ---------- 停損分析")]
    assert "sh=p=>{const v=x8Sh(p);return v==null&&own?0:v;}" in rk
    assert "if(d)window._v4oTF=d.today_final||null;" in s


def test_400_user_messages_kept_and_signal_check_text_neutral():
    out = members._strip_internal({"error": "股票代號格式不正確"}, errs=False)
    assert out["error"] == "股票代號格式不正確"
    import inspect
    src = inspect.getsource(members.scrub_private)
    assert "_strip_internal(data, errs=resp.status_code == 200)" in src
    hsrc = open(os.path.join(os.path.dirname(_HTML), "..", "health.py"), encoding="utf-8").read()
    assert "_MEMBER_STATUS_TEXT.get(_st, _st)" in hsrc and "'—' if _sc is None else _sc" in hsrc


def test_positions_fetch_failure_not_shown_as_empty():
    s = _src()
    assert "psErr:!ps" in s and "if(_x8.h.psErr){" in _fn(s, "h8Draw")
    rk = s[s.index("async function rk9Load("):s.index("// ---------- 停損分析")]
    assert "if(!ps){el.innerHTML=" in rk
    # 多單／空單合計各自判斷
    h8 = _fn(s, "h8Draw")
    assert "sumW(isL," in h8 and "sumW(p=>!isL(p)," in h8


def test_fallback_slot_label_neutral_for_members():
    f = _fn(_src(), "s8Pub")
    assert "is-owner')?'08:55 備援定案':'盤前正式定案'" in f


def _sig():
    return {"code": "2330", "name": "台積電", "direction": "buy", "entry": 1000, "stop": 950, "target1": 1100,
            "rr1": 2.0, "risk_twd": 12345, "risk_pct": 1.2, "suggested_shares": 3000, "suggested_lots": 3000,
            "score": 80, "generated_at": "2026-12-04T08:20:00+08:00"}


def _explain(monkeypatch, owner):
    import app as app_module
    from state_store import store
    monkeypatch.setattr(store, "get_recent_signals", lambda limit=60, strict=False: [_sig()])
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: owner)
    with app_module.app.test_request_context("/api/explain/signal?code=2330"):
        return json.dumps(app_module.api_explain_signal().get_json(), ensure_ascii=False)


def test_explain_signal_hides_shares_and_risk_amount_for_members(monkeypatch):
    member = _explain(monkeypatch, False)
    assert "TWD" not in member
    assert "12,345" not in member and "3,000 股" not in member
    assert "風報比 1:2.0" in member                           # 公開資訊照常
    owner = _explain(monkeypatch, True)
    assert "單筆風險 TWD 12,345" in owner and "建議 3,000 股" in owner


def test_today_final_read_error_is_unknown_not_none(monkeypatch):
    """Codex 二次審查：資料庫讀不到定案標記時不能判成「今日沒有正式訊號」。"""
    from datetime import datetime, timedelta, timezone
    import app as app_module
    import freshness
    fixed = datetime(2026, 12, 3, 9, 30, tzinfo=timezone(timedelta(hours=8)))

    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed if tz is not None and tz is not timezone.utc else datetime.now(tz)
    monkeypatch.setattr(app_module, "datetime", _DT)
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: True)

    class _S:
        def read_meta(self, key):
            return ("error", None)
    assert app_module._today_final_status(_S())["state"] == "unknown"

    class _M:
        def read_meta(self, key):
            return ("missing", None)
    assert app_module._today_final_status(_M())["state"] == "missing"


def test_fallback_scan_slot_neutral_in_member_api():
    out = members._strip_internal({"signals": [{"code": "2330", "scan_slot": "fallback_0855"}, {"scan_slot": "0820"}]})
    assert out["signals"][0]["scan_slot"] == "final" and out["signals"][1]["scan_slot"] == "0820"
    s = _src()
    assert "else if(sl==='final')t='盤前正式定案';" in _fn(s, "s8Pub")
    assert "'08:20 定案進行中…（08:55 有備援定案）':'今日正式訊號定案中…'" in s
    assert "_mw.resErr?'搜尋失敗，請稍後再試':'搜尋中…'" in s
