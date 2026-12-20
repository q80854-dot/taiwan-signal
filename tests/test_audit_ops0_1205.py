"""2026-12-05 全系統稽核第 0 批「營運保護」：
F-06 AI 用量／預算保護不可低估花費：
- 資料庫讀取失敗或紀錄格式不符時，不覆寫用量歷史；暫存依「發生時的台北日期＋供應商」彙總，不因筆數丟帳
- 有未寫入的用量時，額度無法確認 → 不呼叫付費 Claude；查額度時會先補寫
- 多條執行緒同時記帳，全部都要記到
- 額度檢查＋預留在同一把鎖內，同時在途的 Claude 請求預留也算進去
- Claude 不再由 SDK 自動重試；逾時／連線錯誤（可能已計費）以保守上界記帳
F-04 逾時後仍在背景跑的工作偏多時告警站主（只告警，不改掃描行為）"""
import copy
import threading
import time
import types
from datetime import datetime, timezone

import anthropic
import pytest

import llm
from _llm_usage_fake_1220 import FakeUsageEvents


class _FS(FakeUsageEvents):
    # 2026-12-20 D05：用量改寫成逐筆事件（llm_usage_events），meta「llm_usage」只剩舊版歷史唯讀；
    # fail_read＝資料庫整個讀寫不到（事件的讀與寫都失敗），set_meta／writes 只用來確認新版不再寫 meta。
    def __init__(self):
        self.m, self.fail_read, self.writes = {}, False, 0

    def read_meta(self, k):
        if self.fail_read:
            return ("error", None)
        return ("ok", copy.deepcopy(self.m[k])) if k in self.m else ("missing", None)

    def get_meta(self, k, d=None):
        return d if self.fail_read else copy.deepcopy(self.m.get(k, d))

    def set_meta(self, k, v):
        self.writes += 1
        self.m[k] = copy.deepcopy(v)
        return True


@pytest.fixture()
def fs(monkeypatch):
    import state_store
    f = _FS()
    monkeypatch.setattr(state_store, "store", f)
    monkeypatch.setattr(llm, "_pending_usage", {}, raising=False)
    monkeypatch.setattr(llm, "_claude_inflight", {"usd": 0.0}, raising=False)
    # 贈送額度期間以「今天」為中心，測試不隨真實日期過期（原本 12/11 額度到期後這裡的花費會算成 0）
    import datetime as _dt
    today = _dt.date.fromisoformat(llm._taipei_today())
    monkeypatch.setenv("ANTHROPIC_CREDIT_START", (today - _dt.timedelta(days=1)).isoformat())
    monkeypatch.setenv("ANTHROPIC_CREDIT_EXPIRES", (today + _dt.timedelta(days=2)).isoformat())
    return f


def _total(fs, prov="anthropic"):
    return fs.usage_total(prov)                          # D05：事件加總（原本讀 meta llm_usage）


def test_read_failure_does_not_wipe_history(fs):
    llm._record_usage("anthropic", "m", 1000, 2000)
    before = dict(_total(fs))
    fs.fail_read = True
    llm._record_usage("anthropic", "m", 10, 20)          # 舊版：讀到 {} → 寫回只剩這一筆
    assert _total(fs) == before and fs.writes == 0 and llm.pending_usage_count() == 1   # D05：不寫 meta、留待補
    assert llm.anthropic_month_spend() is None           # 讀不到 → 額度無法確認
    fs.fail_read = False
    spent = llm.anthropic_month_spend()                  # 恢復後查額度會先補寫，再回傳完整花費
    assert _total(fs) == {"calls": 2, "in": 1010, "out": 2020} and llm._pending_usage == {}
    assert spent == round(1010 / 1e6 * 4 + 2020 / 1e6 * 20, 4)


def test_many_pending_records_are_not_dropped(fs):
    fs.fail_read = True
    for _ in range(500):                                 # 舊版只留最後 200 筆
        llm._record_usage("anthropic", "m", 1, 1)
    fs.fail_read = False
    assert llm.flush_pending_usage() is True
    assert _total(fs) == {"calls": 500, "in": 500, "out": 500}


def test_pending_keeps_original_taipei_date(fs, monkeypatch):
    real_dt = llm.datetime

    class _D(real_dt):
        t = datetime(2026, 12, 4, 15, 59, tzinfo=timezone.utc)     # 台北 12/04 23:59

        @classmethod
        def now(cls, tz=None):
            return cls.t
    monkeypatch.setattr(llm, "datetime", _D)
    fs.fail_read = True
    llm._record_usage("anthropic", "m", 7, 8)
    _D.t = datetime(2026, 12, 4, 16, 1, tzinfo=timezone.utc)        # 補寫時已是台北 12/05
    fs.fail_read = False
    llm._record_usage("gemini", "g", 1, 1)
    u = llm.usage()                                       # D05：事件加總（原本讀 meta）
    bd = u["by_day"]
    assert bd["2026-12-04"]["anthropic"] == {"calls": 1, "in": 7, "out": 8}
    assert "anthropic" not in bd.get("2026-12-05", {})
    assert u["last"]["provider"] == "gemini"


def test_malformed_record_is_not_overwritten(fs):
    fs.m["llm_usage"] = ["不是用量格式"]
    llm._record_usage("anthropic", "m", 1, 1)
    assert fs.m["llm_usage"] == ["不是用量格式"] and fs.writes == 0
    assert llm.anthropic_month_spend() is None


def test_malformed_record_blocks_spend_even_without_pending(fs):
    fs.m["llm_usage"] = None                             # 合法 JSON null 不是「沒有紀錄」
    assert llm.anthropic_month_spend() is None
    del fs.m["llm_usage"]
    assert llm.anthropic_month_spend() == 0.0            # 真的沒有紀錄＝0


def test_write_exception_keeps_pending_and_does_not_raise(fs, monkeypatch):
    def boom(evs):
        raise RuntimeError("db write down")
    monkeypatch.setattr(fs, "insert_llm_usage_events", boom)     # D05：寫入改為事件表
    llm._record_usage("anthropic", "m", 5, 6)            # 不可往外丟例外（否則已拿到的回覆會作廢）
    assert llm.pending_usage_count() == 1
    assert llm.anthropic_month_spend() is None


def test_concurrent_records_all_counted(fs, monkeypatch):
    orig_read, orig_get = fs.read_meta, fs.get_meta

    def slow_read(k):
        r = orig_read(k)
        time.sleep(0.01)                                 # 放大讀-改-寫的競態窗口
        return r

    def slow_get(k, d=None):
        r = orig_get(k, d)
        time.sleep(0.01)
        return r
    monkeypatch.setattr(fs, "read_meta", slow_read)
    monkeypatch.setattr(fs, "get_meta", slow_get)
    ts = [threading.Thread(target=llm._record_usage, args=("gemini", "g", 1, 1)) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert _total(fs, "gemini")["calls"] == 8


def _fake_claude(monkeypatch, exc=None, gate=None):
    rec, init = [], {}

    class C:
        def __init__(self, **kw):
            init.update(kw)
            self.messages = types.SimpleNamespace(create=self._create)

        def _create(self, **k):
            if gate:
                gate.wait(2)
            if exc:
                raise exc
            return types.SimpleNamespace(usage=types.SimpleNamespace(input_tokens=1, output_tokens=1),
                                         model="m", stop_reason="end_turn",
                                         content=[types.SimpleNamespace(type="text", text="ok")])
    monkeypatch.setattr(anthropic, "Anthropic", C)
    monkeypatch.setattr(llm, "_record_usage", lambda *a: rec.append(a))
    monkeypatch.setattr(llm, "anthropic_credit_active", lambda: True)
    monkeypatch.setattr(llm, "_key", lambda p: "k")
    return rec, init


@pytest.mark.parametrize("exc", [anthropic.APITimeoutError(request=None),
                                 anthropic.APIConnectionError(request=None)])
def test_claude_timeout_is_recorded_conservatively(monkeypatch, exc):
    monkeypatch.setattr(llm, "_claude_inflight", {"usd": 0.0})
    monkeypatch.setattr(llm, "anthropic_month_spend", lambda: 0.0)
    rec, init = _fake_claude(monkeypatch, exc=exc)
    user = "使用者內容" * 100
    with pytest.raises(type(exc)):
        llm._anthropic("系統", user, 4000, 60)
    assert init["max_retries"] == 0
    assert rec and rec[0][0] == "anthropic"
    assert rec[0][2] >= len(("系統" + user).encode("utf-8"))   # 輸入取 UTF-8 位元組上界
    assert rec[0][3] >= 16000                                   # 輸出以上限估算，寧可高估
    assert llm._claude_inflight["usd"] == 0.0                   # 預留已釋放


def test_concurrent_claude_calls_reserve_budget(monkeypatch):
    """額度只夠一次時，同時兩個請求只放行一個（舊版兩個都會通過檢查）。"""
    monkeypatch.setattr(llm, "_claude_inflight", {"usd": 0.0})
    monkeypatch.setenv("ANTHROPIC_MONTHLY_BUDGET_USD", "0.9")
    monkeypatch.setattr(llm, "anthropic_month_spend", lambda: 0.0)
    gate = threading.Event()
    _fake_claude(monkeypatch, gate=gate)
    out = []
    t = threading.Thread(target=lambda: out.append(llm._anthropic("s", "u", 4000, 60)))
    t.start()
    for _ in range(200):
        if llm._claude_inflight["usd"] > 0:
            break
        time.sleep(0.01)
    assert llm._anthropic("s", "u", 4000, 60) is None           # 第二個：0 + 0.5 在途 + 0.5 > 0.9
    gate.set()
    t.join()
    assert out == ["ok"] and llm._claude_inflight["usd"] == 0.0


# ── F-04：逾時後仍在背景跑的工作偏多時告警站主（只告警，不改掃描行為） ──
@pytest.fixture()
def orphan_env(monkeypatch):
    import scanner
    import telegram_bot
    sent = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, level="info", **k: sent.append((msg, level, k)))
    monkeypatch.setattr(scanner, "_ORPHAN_ALERT_LAST", {"ts": 0.0})
    monkeypatch.setenv("ORPHAN_ALERT_THRESHOLD", "5")
    return scanner, sent


def test_orphan_alert_fires_only_at_threshold_owner_only(orphan_env, monkeypatch):
    scanner, sent = orphan_env
    assert scanner._orphan_alert({"orphans_peak": 4, "orphans_alive": 4, "threads": 30, "rss_mb": 300}, background=False) is False
    assert sent == []
    assert scanner._orphan_alert({"orphans_peak": 5, "orphans_alive": 2, "threads": 30, "rss_mb": None}, background=False) is True
    msg, level, kw = sent[0]
    assert level == "warning" and kw.get("private") is True           # 只送站主本人
    assert "峰值 5" in msg and "— MB" in msg
    monkeypatch.setenv("ORPHAN_ALERT_THRESHOLD", "abc")
    assert scanner._orphan_alert_threshold() == 8


def test_orphan_alert_cooldown(orphan_env):
    scanner, sent = orphan_env
    assert scanner._orphan_alert({"orphans_peak": 9, "orphans_alive": 9}, background=False) is True
    assert scanner._orphan_alert({"orphans_peak": 12, "orphans_alive": 3}, background=False) is False   # 6 小時內不重送
    assert len(sent) == 1


def test_orphan_alert_runs_in_background_and_never_raises(orphan_env, monkeypatch):
    scanner, _ = orphan_env
    import telegram_bot
    done = threading.Event()

    def slow_fail(*a, **k):
        done.set()
        raise RuntimeError("tg down")
    monkeypatch.setattr(telegram_bot, "send_alert", slow_fail)
    assert scanner._orphan_alert({"orphans_peak": 99}) is True        # 立刻回來，不等送出
    assert done.wait(2)


# ── F-01：訊號血緣多記部署 commit 與行為旗標；config_hash 不變、不記私人設定 ──
def test_provenance_adds_commit_and_flags_without_changing_hash(monkeypatch):
    import config
    import state_store
    import strategy_version as sv
    monkeypatch.setenv("RENDER_GIT_COMMIT", "abcdef1234567890")
    monkeypatch.setattr(state_store, "_PROVENANCE_CACHE", None)
    p = state_store._champion_provenance()
    assert p["config_hash"] == sv.config_hash() and sv.config_hash().startswith("f233cd85a876")
    assert p["code_commit"] == "abcdef123456"
    assert p["behavior_flags"] == {n: getattr(config, n) for n in state_store._BEHAVIOR_FLAGS}
    assert not set(state_store._BEHAVIOR_FLAGS) & set(sv._TRACKED)
    assert "ACCOUNT_BALANCE_TWD" not in p["behavior_flags"]         # 本金不可寫進訊號
    monkeypatch.setattr(state_store, "_PROVENANCE_CACHE", None)


@pytest.mark.parametrize("bad", [{}, {"total": {"anthropic": {"calls": 1, "in": 9, "out": 9}}},
                                 {"by_day": {"2026-12-01": []}, "total": {}},
                                 {"by_day": {"2026-12-01": {"anthropic": {"calls": 1, "in": -5, "out": 0}}}, "total": {}},
                                 {"by_day": {"2026-12-01": {"anthropic": {"calls": 1, "in": "9", "out": 0}}}, "total": {}},
                                 {"by_day": {}, "total": {"anthropic": {"calls": True}}},
                                 {"by_day": {"2026-12-01": {"anthropic": {"calls": 1}}}, "total": {}},
                                 {"by_day": {"2026-12-1": {"anthropic": {"calls": 1, "in": 9, "out": 9}}}, "total": {}},
                                 {"by_day": {"2026-12-01\n": {"anthropic": {"calls": 1, "in": 9, "out": 9}}}, "total": {}},
                                 {"by_day": {"２０２６-１２-０１": {"anthropic": {"calls": 1, "in": 9, "out": 9}}}, "total": {}}])
def test_malformed_nested_usage_blocks_spend_and_is_not_overwritten(fs, bad):
    fs.m["llm_usage"] = copy.deepcopy(bad)
    assert llm.anthropic_month_spend() is None
    llm._record_usage("anthropic", "m", 1, 1)
    # D05：新版不寫 meta，舊紀錄格式不對也照樣記事件；舊紀錄不被覆寫、額度仍無法確認
    assert fs.m["llm_usage"] == bad and fs.writes == 0 and not llm.has_pending_usage()
    assert _total(fs) == {"calls": 1, "in": 1, "out": 1} and llm.anthropic_month_spend() is None


def test_flush_job_writes_pending_without_new_ai_calls(fs):
    import app as app_module
    fs.fail_read = True
    llm._record_usage("anthropic", "m", 3, 4)
    fs.fail_read = False
    app_module.job_llm_usage_flush()                     # 排程補寫：不需要新的 AI 請求或有人查額度
    assert _total(fs) == {"calls": 1, "in": 3, "out": 4} and not llm.has_pending_usage()
    w, n = fs.writes, fs.ev_inserts
    app_module.job_llm_usage_flush()                     # 沒有暫存時不碰資料庫
    assert fs.writes == w and fs.ev_inserts == n


def test_usage_report_is_one_snapshot(fs):
    fs.fail_read = True
    llm._record_usage("anthropic", "m", 1_000_000, 0)
    fs.fail_read = False
    rep = llm.usage_report()                              # 補寫後讀一次：用量與花費一致
    assert rep["pending"] is False and rep["usage"]["total"]["anthropic"]["in"] == 1_000_000
    assert rep["claude_usd"] == llm._claude_spend_from(rep["usage"])


def test_existing_record_written_by_old_code_is_valid():
    """舊版 _record_usage 寫出的格式（三個計數一起初始化、%Y-%m-%d 日期）必須通過新驗證，否則 Claude 會被永久停用。"""
    old = {"by_day": {"2026-12-03": {"gemini": {"calls": 3, "in": 10, "out": 5},
                                     "anthropic": {"calls": 1, "in": 100, "out": 2000}}},
           "total": {"gemini": {"calls": 3, "in": 10, "out": 5}, "anthropic": {"calls": 1, "in": 100, "out": 2000}},
           "last": {"at": "2026-12-03T01:00:00+00:00", "provider": "anthropic", "model": "m", "in": 100, "out": 2000}}
    assert llm._valid_usage(old)


def test_usage_api_uses_single_snapshot(monkeypatch):
    """/api/usage 只呼叫一次 usage_report()，不另外再查花費（前後資料一致）；會員看不到。"""
    import uuid
    import members
    import app as app_module
    from test_admin_tools import _login
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    calls = []
    monkeypatch.setattr(llm, "usage_report", lambda: calls.append(1) or {
        "usage": {"by_day": {}, "total": {"anthropic": {"calls": 1, "in": 1, "out": 1}}}, "claude_usd": 0.5, "pending": False})
    monkeypatch.setattr(llm, "anthropic_month_spend", lambda: (_ for _ in ()).throw(AssertionError("不可另外查")))
    c = app_module.app.test_client()
    _login(c, "member-" + uuid.uuid4().hex[:6] + "@example.com")
    assert c.get("/api/usage").status_code in (401, 403)
    c = app_module.app.test_client()
    _login(c, "owner-default@example.test")
    r = c.get("/api/usage")
    assert r.status_code == 200
    body = r.get_json()["llm"]
    assert body["claude_month_usd"] == 0.5 and body["pending_unwritten"] is False and calls == [1]
    monkeypatch.setattr(llm, "usage_report", lambda: {"usage": None, "claude_usd": None, "pending": True})
    body = c.get("/api/usage").get_json()["llm"]
    assert body["usage_unknown"] is True and body["claude_month_usd"] is None and body["pending_unwritten"] is True
    assert "llm_error" not in c.get("/api/usage").get_json()


@pytest.mark.parametrize("stored", [["非空陣列"], {"by_day": {}}])
def test_usage_report_unknown_does_not_reread(fs, stored, monkeypatch):
    fs.m["llm_usage"] = stored
    monkeypatch.setattr(llm, "usage", lambda: (_ for _ in ()).throw(AssertionError("失敗時不可在鎖外重讀")))
    rep = llm.usage_report()
    assert rep == {"usage": None, "claude_usd": None, "pending": False, "pending_count": 0}   # D05：多回待補筆數
