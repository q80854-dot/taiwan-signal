"""2026-12-20 外部審查 M06：權重與中繼資料要一起切換（離線，用測試專用的暫存 SQLite，不連正式資料庫）。

讀者只能看到「完整舊版」或「完整新版」：每次交易提交後都另開連線讀一次兩個鍵，檢查沒有半新半舊。
- 第二筆失敗（資料庫層觸發器拒寫 champion）→ 整筆回滾，舊版完整保留。
- 兩次同時採用 → 只有一次真的寫入，另一次冪等或忙碌，最後狀態一致。
- 一般訓練：寫入當下（同一交易內）確認沒有已採用版本；先檢查後寫入之間冒出 champion 也不覆寫。
"""
import contextlib
import datetime as dt
import json
import sqlite3
import threading

import numpy as np
import pytest

import learning_model as lm
import shadow
import state_store as ss

_ORIG_DATED = lm._walkforward_eval_dated


def _rows_half(days=50, per_day=10, seed=11):
    rng = np.random.default_rng(seed)
    base = dt.date(2026, 3, 2)
    rows = []
    for d in range(days):
        day = base + dt.timedelta(days=d)
        for j in range(per_day):
            win = j % 2 == 0
            rows.append({"bar_date": day.isoformat(), "exit_date": (day + dt.timedelta(days=2)).isoformat(),
                         "score": float(rng.standard_normal()), "r_multiple": 1.0 if win else -1.0,
                         "kind": "candidate",
                         "features": json.dumps({"f1": (1.0 if win else -1.0) + 0.1 * float(rng.standard_normal())})})
    return rows


@pytest.fixture()
def sqlite_store(tmp_path, monkeypatch):
    path = str(tmp_path / "lm_m06.db")
    monkeypatch.setattr(ss, "DB_PATH", path)
    st = ss.StateStore()
    monkeypatch.setattr(shadow, "_ready", shadow._ready)      # 在暫存資料庫建過表不算數，測完還原（否則後面的測試以為表已建好）
    monkeypatch.setattr(ss, "store", st)
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _rows_half())
    monkeypatch.setattr(lm, "_COMPETITION_CONFIGS", [c for c in lm._COMPETITION_CONFIGS if c["id"] == "features_only"])
    monkeypatch.setattr(lm, "_walkforward_eval_dated",
                        lambda *a, **kw: {"ok": True, "model_auc": 0.9, "brier": 0.2, "n_eval": 10})
    return st, path


def _raw_pair(path):
    c = sqlite3.connect(path)
    try:
        got = dict(c.execute("SELECT key, value FROM meta WHERE key IN (?,?)",
                             (lm.META_KEY, lm.CHAMPION_KEY)).fetchall())
    finally:
        c.close()
    return got.get(lm.META_KEY), got.get(lm.CHAMPION_KEY)


def _spy_commits(monkeypatch, path, snaps):
    """每次 _conn() 交易結束（提交或回滾）後，另開連線讀一次權重與中繼資料。"""
    orig = ss.StateStore._conn

    @contextlib.contextmanager
    def spy(self):
        try:
            with orig(self) as c:
                yield c
        finally:
            snaps.append(_raw_pair(path))
    monkeypatch.setattr(ss.StateStore, "_conn", spy)


def _old_model(st):
    old_m = {"keys": ["f1"], "mean": [0.0], "std": [1.0], "w": [9.0], "b": 0.0, "config_id": "features_only",
             "version_id": "mv_old"}
    old_c = {"config_id": "features_only", "label": "只用特徵（不含規則分數）", "version_id": "mv_old"}
    assert st.set_meta(lm.META_KEY, old_m) and st.set_meta(lm.CHAMPION_KEY, old_c)
    return old_m, old_c


def test_m06_readers_never_see_half_new_version(sqlite_store, monkeypatch):
    st, path = sqlite_store
    s0 = _raw_pair(path)
    out = lm.run_challengers()
    assert out["promotable"] is True
    snaps = []
    _spy_commits(monkeypatch, path, snaps)
    res = lm.promote_champion("features_only", evaluation_id=out["evaluation_id"])
    assert res["ok"] is True
    s1 = _raw_pair(path)
    assert s1 != s0
    assert all(s in (s0, s1) for s in snaps), "讀者看到半新半舊的組合"
    m, c = (json.loads(x) for x in s1)
    assert m["version_id"] == c["version_id"] and m["evaluation_id"] == c["evaluation_id"] == out["evaluation_id"]


def test_m06_second_write_failure_rolls_back(sqlite_store, monkeypatch):
    st, path = sqlite_store
    _old_model(st)
    s0 = _raw_pair(path)
    out = lm.run_challengers()
    # 資料庫層讓第二筆（champion 中繼資料）寫入失敗
    c = sqlite3.connect(path)
    c.execute("CREATE TRIGGER fail_champ BEFORE INSERT ON meta WHEN NEW.key='%s' "
              "BEGIN SELECT RAISE(ABORT, 'boom'); END" % lm.CHAMPION_KEY)
    c.commit(); c.close()
    snaps = []
    _spy_commits(monkeypatch, path, snaps)
    res = lm.promote_champion("features_only", evaluation_id=out["evaluation_id"])
    assert res["ok"] is False
    assert _raw_pair(path) == s0                                          # 完整舊版
    assert all(s == s0 for s in snaps)                                    # 過程中也沒人看到新權重


def test_m06_concurrent_promotes_write_once(sqlite_store, monkeypatch):
    st, path = sqlite_store
    out = lm.run_challengers()
    eid = out["evaluation_id"]
    writes = []
    orig = ss.StateStore.write_metas_atomic

    def counting(self, items, expect=None):
        r = orig(self, items, expect)
        if r == "ok":
            writes.append(sorted(items))
        return r
    monkeypatch.setattr(ss.StateStore, "write_metas_atomic", counting)
    results = []
    barrier = threading.Barrier(2)

    def go():
        barrier.wait()
        results.append(lm.promote_champion("features_only", evaluation_id=eid))
    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]; [t.join(60) for t in ts]
    assert len(results) == 2
    assert len(writes) == 1                                               # 只寫一次
    oks = [r for r in results if r.get("ok")]
    others = [r for r in results if not r.get("ok")]
    assert len(oks) >= 1 and all(r.get("code") == "busy" for r in others)
    m, c = (json.loads(x) for x in _raw_pair(path))
    assert m["version_id"] == c["version_id"]


def test_m06_atomic_write_expect_conflict(sqlite_store):
    """交易式寫入的前提不符（現任已被換掉）→ 不寫入。"""
    st, path = sqlite_store
    old_m, old_c = _old_model(st)
    r = st.write_metas_atomic({lm.META_KEY: {"keys": ["x"]}, lm.CHAMPION_KEY: {"config_id": "x"}},
                              expect={lm.CHAMPION_KEY: {"config_id": "something_else"}})
    assert r == "conflict"
    assert json.loads(_raw_pair(path)[0]) == old_m
    r2 = st.write_metas_atomic({lm.META_KEY: {"keys": ["x"]}}, expect={lm.CHAMPION_KEY: old_c})
    assert r2 == "ok" and json.loads(_raw_pair(path)[0]) == {"keys": ["x"]}
    st_, vals = st.read_metas([lm.META_KEY, lm.CHAMPION_KEY, "no_such_key"])
    assert st_ == "ok" and vals == {lm.META_KEY: {"keys": ["x"]}, lm.CHAMPION_KEY: old_c}


def test_m06_training_rechecks_champion_at_write_time(sqlite_store, monkeypatch):
    monkeypatch.setattr(lm, "_walkforward_eval_dated", _ORIG_DATED)
    """訓練先檢查時還沒有 champion、寫入前一刻有人採用了 → 寫入時（同一交易）再確認，不覆寫。"""
    st, path = sqlite_store
    old_m, old_c = _old_model(st)
    real = st.read_meta
    monkeypatch.setattr(st, "read_meta",
                        lambda k: ("missing", None) if k == lm.CHAMPION_KEY else real(k))   # 檢查當下看起來沒有
    out = lm.train_and_eval(persist=True)
    assert out["persisted"] is False
    assert json.loads(_raw_pair(path)[0]) == old_m                        # champion 的權重沒被蓋掉


def test_m06_training_writes_versioned_object_when_no_champion(sqlite_store, monkeypatch):
    monkeypatch.setattr(lm, "_walkforward_eval_dated", _ORIG_DATED)
    st, path = sqlite_store
    out = lm.train_and_eval(persist=True)
    assert out["persisted"] is True
    m = json.loads(_raw_pair(path)[0])
    assert m["version_id"].startswith("mv_") and m["source"] == "training"
    assert m["config_id"] == "rule_feats_l2_1" or m["config_id"] is None
