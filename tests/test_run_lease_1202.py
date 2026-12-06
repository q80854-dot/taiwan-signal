"""2026-12-02 Codex 審查 [01]：跨實例執行權（部署交接時新舊兩台不會同時跑同一個掃描時段／08:20 定案）。"""
import time

import scanner as scanner_mod
from scanner import TWScanEngine, _RunLease
from state_store import store


def test_lease_exclusive_and_takeover_after_expiry(monkeypatch):
    assert store.acquire_lease("t:k", "A", 60)
    assert not store.acquire_lease("t:k", "B", 60)                 # 另一台拿不到
    assert store.renew_lease("t:k", "A", 60) and not store.renew_lease("t:k", "B", 60)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 120)        # A 當機、租約逾期
    assert store.acquire_lease("t:k", "B", 60)                     # B 接手
    assert not store.renew_lease("t:k", "A", 60)                   # A 回來也續不了約（fence）
    store.release_lease("t:k", "A")                                # 非持有者釋放無效
    assert store.lease_info("t:k")["holder"] == "B"
    store.release_lease("t:k", "B")
    assert store.lease_info("t:k") is None


def test_scan_skips_when_other_instance_holds_lease(monkeypatch):
    eng = TWScanEngine()
    ran = []
    monkeypatch.setattr(eng, "_run_daily_scan_impl", lambda: ran.append(1) or {"ok": True})
    today = scanner_mod.datetime.now(scanner_mod.timezone(scanner_mod.timedelta(hours=8))).strftime("%Y-%m-%d")
    assert store.acquire_lease(f"scan:{today}:1630", "other-instance", 600)
    assert eng.run_daily_scan() is None and ran == []
    store.release_lease(f"scan:{today}:1630", "other-instance")
    assert eng.run_daily_scan() == {"ok": True} and ran == [1]
    assert store.lease_info(f"scan:{today}:1630") is None          # 結束後釋放


def test_scheduled_scan_skips_completed_slot_but_manual_runs(monkeypatch):
    eng = TWScanEngine()
    ran = []
    monkeypatch.setattr(eng, "_run_daily_scan_impl", lambda: ran.append(1) or {"ok": True})
    today = scanner_mod.datetime.now(scanner_mod.timezone(scanner_mod.timedelta(hours=8))).strftime("%Y-%m-%d")
    store.set_meta(f"scan_slot_done:{today}:1830", {"at": "x"})
    assert eng.run_daily_scan(mode="addon", slot="1830") is None and ran == []   # 另一台已完成 → 排程不重跑
    assert eng.run_daily_scan(mode="addon", slot="1830", manual=True) == {"ok": True} and ran == [1]


def test_fence_blocks_write_after_lease_lost(monkeypatch):
    eng = TWScanEngine()
    alerts = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: alerts.append(m))
    lease = _RunLease("t:fence")
    assert lease.acquire()
    eng._lease = lease
    assert eng._lease_fence("測試")
    store.release_lease("t:fence", lease.holder)
    assert store.acquire_lease("t:fence", "someone-else", 60)      # 被接手
    assert not eng._lease_fence("測試") and alerts and "失去執行權" in alerts[0]
    lease.release()
    eng._lease = None
    store.release_lease("t:fence", "someone-else")


def test_consensus_fallback_yields_to_running_0820(monkeypatch):
    import config
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    eng = TWScanEngine()
    target = eng.target_session()
    monkeypatch.setattr(store, "get_meta", lambda k, d=None, _g=store.get_meta: None if k.startswith("consensus_done") else _g(k, d))
    monkeypatch.setattr(store, "read_meta", lambda k, _r=store.read_meta:     # 2026-12-06：備援改用 read_meta 讀定案標記
                        ("missing", None) if k.startswith(("consensus_done", "consensus_state")) else _r(k))
    today = scanner_mod.datetime.now(scanner_mod.timezone(scanner_mod.timedelta(hours=8))).strftime("%Y-%m-%d")
    slot = config.SESSION_CONSENSUS.get("final_slot", "0820")
    assert store.acquire_lease(f"scan:{today}:{slot}", "other-instance", 600)
    # 另一台的 08:20 仍在跑 → 不備援定案；2026-12-06 NEW-05 起回 busy 讓排程記待複查（原本回 None 直接放棄）
    assert eng.run_consensus_fallback() == {"ok": False, "reason": "busy"}
    assert not eng.is_scanning                                     # 本機鎖已放回
    store.release_lease(f"scan:{today}:{slot}", "other-instance")
    assert target
