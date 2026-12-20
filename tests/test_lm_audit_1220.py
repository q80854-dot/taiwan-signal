"""2026-12-20 外部審查 M01／M04／M05／M07：影子學習模型的採用關卡（只影響 shadow 平行評分，不影響正式訊號）。

全部離線：記憶體 store 替身＋合成資料，不連資料庫。
- M01：規則基準失敗、單一類別、現任讀取錯誤、未知設定、缺同批結果 → 不得推薦、不得落庫，回傳明確原因；
       「資料量通過」（gates_ok）與「允許採用」（promotable）是兩個欄位，後端採用時再判斷一次。
- M04：主要協定（M03）失敗時，舊排名只當診斷，推薦為空、不可採用。
- M05：評估產生不可變 evaluation_id；採用時重算比對，資料或現任有變就回 stale（API 409），重複點選冪等。
- M07：揭露事件按資料版本記錄；讀取失敗不重設計數；舊排名口徑不讀新封存段。
"""
import datetime as dt
import json
import sys

import numpy as np
import pytest

import learning_model as lm
import state_store


class _MemStore:
    """記憶體 meta 替身；可指定某些鍵讀取失敗或寫入失敗，並記錄每次寫入。"""
    def __init__(self, init=None, read_error=(), write_fail=()):
        self.box = dict(init or {})
        self.read_error = set(read_error)
        self.write_fail = set(write_fail)
        self.writes = []

    def read_meta(self, k):
        if k in self.read_error:
            return ("error", None)
        return ("ok", json.loads(json.dumps(self.box[k]))) if k in self.box else ("missing", None)

    def get_meta(self, k, default=None):
        return json.loads(json.dumps(self.box[k])) if k in self.box else default

    def set_meta(self, k, v):
        if k in self.write_fail:
            return False
        self.box[k] = json.loads(json.dumps(v))
        self.writes.append(k)
        return True


def _rows_half(days=50, per_day=10, seed=11, all_win_from=None):
    """50 日、每日 10 筆、每日勝負對半；f1 幾乎完全分開勝負（選中者 AUC≈1），規則分數是雜訊。"""
    rng = np.random.default_rng(seed)
    base = dt.date(2026, 3, 2)
    rows = []
    for d in range(days):
        day = base + dt.timedelta(days=d)
        for j in range(per_day):
            win = (j % 2 == 0) or (all_win_from is not None and d >= all_win_from)
            f1 = (1.0 if win else -1.0) + 0.1 * float(rng.standard_normal())
            rows.append({"bar_date": day.isoformat(), "exit_date": (day + dt.timedelta(days=2)).isoformat(),
                         "score": float(rng.standard_normal()), "r_multiple": 1.0 if win else -1.0,
                         "kind": "candidate", "features": json.dumps({"f1": f1})})
    return rows


def _rows_strong(n=800, seed=7, days=120):
    rng = np.random.default_rng(seed)
    base = dt.date(2026, 6, 1)
    rows = []
    for i in range(n):
        x = float(rng.standard_normal())
        off = int(i * days / n)
        rows.append({"bar_date": (base + dt.timedelta(days=off)).isoformat(),
                     "exit_date": (base + dt.timedelta(days=off + 3)).isoformat(),
                     "score": x * 0.9 + 0.5 * float(rng.standard_normal()),
                     "r_multiple": x + 0.3 * float(rng.standard_normal()), "kind": "candidate",
                     "features": json.dumps({"f1": x})})
    return rows


_FEATURES_ONLY = [c for c in lm._COMPETITION_CONFIGS if c["id"] == "features_only"]


def _setup(monkeypatch, store, rows, only_features=True):
    """固定內層（dev）排名：features_only 第一；可只留 features 候選。"""
    monkeypatch.setattr(state_store, "store", store)
    box = {"rows": rows}
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": box["rows"])
    if only_features:
        monkeypatch.setattr(lm, "_COMPETITION_CONFIGS", list(_FEATURES_ONLY))

    def _fixed_rank(*a, **kw):
        return {"ok": True, "model_auc": 0.9 if kw.get("mode") == "features" else 0.6,
                "brier": 0.2, "n_eval": 10}
    monkeypatch.setattr(lm, "_walkforward_eval_dated", _fixed_rank)
    return box


def _fail_sealed(monkeypatch, mode_to_fail):
    """只讓「封存段」那一次的指定模式擬合丟例外（模擬規則基準／現任擬合出錯），其他路徑不受影響。"""
    orig = lm._apply_mode

    def wrapped(keys, use_score, mode):
        if mode == mode_to_fail and sys._getframe(1).f_code.co_name == "_sealed_eval":
            raise RuntimeError("注入：封存段擬合失敗")
        return orig(keys, use_score, mode)
    monkeypatch.setattr(lm, "_apply_mode", wrapped)


def _no_model_written(store):
    return lm.META_KEY not in store.box and lm.CHAMPION_KEY not in store.box


# ═══════════════════════ M01 ═══════════════════════
def test_m03_missing_baseline_cannot_promote(monkeypatch):
    """審查指定案例：選中者有效、規則基準擬合出錯 → promote 必須空，並有比較失敗原因；採用前後模型版本不變。"""
    st = _MemStore()
    _setup(monkeypatch, st, _rows_half())
    _fail_sealed(monkeypatch, "rule")
    out = lm.run_challengers()
    m = out["m03"]
    assert m["ok"] is True and m["selected_id"] == "features_only"
    assert m["sealed_once"]["selected"]["auc"] is not None             # 選中者有效
    assert m["sealed_once"]["baseline_rule"] is None                    # 基準空
    assert out["gates_ok"] is True                                      # 資料量通過
    assert out["recommendation"]["promote"] is None                     # 但不可推薦
    assert out["promotable"] is False
    assert "規則基準" in out["recommendation"]["reason"]
    assert any("規則基準" in r for r in out["block_reasons"])
    res = lm.promote_champion("features_only", evaluation_id=out["evaluation_id"])
    assert res["ok"] is False
    assert _no_model_written(st)                                        # 後端採用前後同一模型版本（權重與中繼資料都沒寫）


def test_m01_champion_read_error_blocks(monkeypatch):
    st = _MemStore(read_error={lm.CHAMPION_KEY})
    _setup(monkeypatch, st, _rows_half())
    out = lm.run_challengers()
    assert out["m03"]["incumbent"]["state"] == "read_error"
    assert out["recommendation"]["promote"] is None and out["promotable"] is False
    assert "現任" in out["recommendation"]["reason"]
    res = lm.promote_champion("features_only", evaluation_id=out["evaluation_id"])
    assert res["ok"] is False and _no_model_written(st)


def test_m01_unknown_champion_config_blocks(monkeypatch):
    st = _MemStore({lm.CHAMPION_KEY: {"config_id": "zzz_removed", "label": "已移除的設定"}})
    _setup(monkeypatch, st, _rows_half())
    out = lm.run_challengers()
    assert out["m03"]["incumbent"]["state"] == "unknown_config"
    assert out["recommendation"]["promote"] is None and out["promotable"] is False
    res = lm.promote_champion("features_only", evaluation_id=out["evaluation_id"])
    assert res["ok"] is False and lm.META_KEY not in st.box


def test_m01_missing_same_batch_champion_result_blocks(monkeypatch):
    champ = {"config_id": "rule_feats_l2_1", "label": "規則＋特徵（標準正則）"}
    st = _MemStore({lm.CHAMPION_KEY: champ})
    _setup(monkeypatch, st, _rows_half(), only_features=False)
    _fail_sealed(monkeypatch, "all")                                    # 現任同批重評擬合出錯
    out = lm.run_challengers()
    assert out["m03"]["incumbent"]["state"] == "readable"
    assert out["m03"]["sealed_once"]["champion_same_batch"] is None
    assert out["recommendation"]["promote"] is None and out["promotable"] is False
    assert "現任" in out["recommendation"]["reason"]


def test_m01_trained_model_without_config_is_unknown(monkeypatch):
    """沒有 champion、但影子評分正在用一份沒記設定的舊訓練模型 → 不能當成「首次使用」略過現任比較。"""
    st = _MemStore({lm.META_KEY: {"keys": ["f1"], "mean": [0.0], "std": [1.0], "w": [0.1], "b": 0.0}})
    _setup(monkeypatch, st, _rows_half())
    out = lm.run_challengers()
    assert out["m03"]["incumbent"]["state"] == "unknown_config"
    assert out["promotable"] is False


def test_m01_single_class_holdout_no_promote(monkeypatch):
    st = _MemStore()
    _setup(monkeypatch, st, _rows_half(all_win_from=40))                # 封存段（最後 10 日）全勝＝單一類別
    out = lm.run_challengers()
    assert out["gates_ok"] is True
    assert out["recommendation"]["promote"] is None and out["promotable"] is False
    assert any("單一類別" in r for r in out["block_reasons"])


def test_m01_first_use_with_valid_baseline_still_evaluates(monkeypatch):
    """已確認沒有現任（first_use）且基準有效時，仍能完成普通評估並推薦。"""
    st = _MemStore()
    _setup(monkeypatch, st, _rows_half())
    out = lm.run_challengers()
    assert out["m03"]["incumbent"]["state"] == "first_use"
    assert out["m03"]["sealed_once"]["baseline_rule"]["auc"] is not None
    assert out["recommendation"]["promote"] == "features_only"
    assert out["promotable"] is True and out["gates_ok"] is True and out["block_reasons"] == []


def test_m01_gates_and_promotable_are_separate(monkeypatch):
    st = _MemStore()
    _setup(monkeypatch, st, _rows_half(days=12, per_day=40))           # 封存段交易日太少 → 資料量不通過
    out = lm.run_challengers()
    assert out["gates_ok"] is False and out["promotable"] is False


# ═══════════════════════ M04 ═══════════════════════
def test_m04_fallback_shows_diagnostics_but_cannot_promote(monkeypatch):
    st = _MemStore()
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _rows_strong())

    def _boom(*a, **k):
        raise RuntimeError("注入：M03 協定失敗")
    monkeypatch.setattr(lm, "_challengers_m03", _boom)
    out = lm.run_challengers()
    assert out["protocol_default"] == "legacy_holdout_ranked"
    assert out["gates_ok"] is True                                       # 舊門檻通過
    assert out["entries"] and all("holdout_auc" in e for e in out["entries"])   # 診斷仍看得到
    assert out["legacy_recommendation"]["promote"] is not None          # 舊排名本來會推薦（只當診斷）
    assert out["recommendation"]["promote"] is None and out["promotable"] is False
    top = out["legacy_recommendation"]["promote"]
    res = lm.promote_champion(top, evaluation_id=out["evaluation_id"])
    assert res["ok"] is False and _no_model_written(st)


# ═══════════════════════ M05 ═══════════════════════
def test_m05_evaluation_id_is_stable_and_complete(monkeypatch):
    st = _MemStore()
    _setup(monkeypatch, st, _rows_half())
    a = lm.run_challengers()
    b = lm.run_challengers()
    assert a["evaluation_id"] == b["evaluation_id"] and a["evaluation_id"].startswith("ev_")
    ev = a["evaluation"]
    dv = ev["data_version"]
    assert dv["n_rows"] == 500 and dv["last_decision_date"] == "2026-04-20"
    assert dv["label_cutoff"] == "2026-04-22" and len(dv["content_hash"]) >= 16
    for k in ("code_version", "config_set_id", "recommendation_id", "incumbent_fingerprint"):
        assert ev.get(k)
    assert ev["recommendation_id"].startswith("features_only")


def test_m05_new_row_after_evaluation_is_stale(monkeypatch):
    st = _MemStore()
    box = _setup(monkeypatch, st, _rows_half())
    out = lm.run_challengers()
    assert out["promotable"] is True
    extra = dict(box["rows"][-1]); extra["r_multiple"] = -0.5
    box["rows"] = box["rows"] + [extra]                                  # 評估後新增一列
    res = lm.promote_champion("features_only", evaluation_id=out["evaluation_id"])
    assert res["ok"] is False and res["code"] == "stale_evaluation"
    assert res["current_evaluation_id"] != out["evaluation_id"]
    assert _no_model_written(st)


def test_m05_label_revision_is_stale(monkeypatch):
    st = _MemStore()
    box = _setup(monkeypatch, st, _rows_half())
    out = lm.run_challengers()
    rows = [dict(r) for r in box["rows"]]
    rows[3]["r_multiple"] = 0.01 if rows[3]["r_multiple"] < 0 else -0.01   # 同一筆標籤修訂（列數不變）
    box["rows"] = rows
    res = lm.promote_champion("features_only", evaluation_id=out["evaluation_id"])
    assert res["ok"] is False and res["code"] == "stale_evaluation" and _no_model_written(st)


def test_m05_missing_evaluation_id_refused(monkeypatch):
    st = _MemStore()
    _setup(monkeypatch, st, _rows_half())
    res = lm.promote_champion("features_only")
    assert res["ok"] is False and res["code"] == "missing_evaluation" and _no_model_written(st)


def test_m05_repeat_click_is_idempotent(monkeypatch):
    st = _MemStore()
    _setup(monkeypatch, st, _rows_half())
    out = lm.run_challengers()
    r1 = lm.promote_champion("features_only", evaluation_id=out["evaluation_id"])
    assert r1["ok"] is True and r1["champion"]["evaluation_id"] == out["evaluation_id"]
    n_writes = st.writes.count(lm.META_KEY)
    r2 = lm.promote_champion("features_only", evaluation_id=out["evaluation_id"])
    assert r2["ok"] is True and r2.get("idempotent") is True
    assert st.writes.count(lm.META_KEY) == n_writes                       # 第二次不重寫
    assert r2["champion"]["version_id"] == r1["champion"]["version_id"]


def test_m05_two_tabs_interleaved(monkeypatch):
    """分頁 A 先評估；資料滾動後分頁 B 重評；A 用舊評估採用 → stale；B 用新評估採用 → 成功。"""
    st = _MemStore()
    box = _setup(monkeypatch, st, _rows_half())
    ev_a = lm.run_challengers()["evaluation_id"]
    box["rows"] = _rows_half(seed=12)                                     # 資料滾動
    ev_b = lm.run_challengers()["evaluation_id"]
    assert ev_a != ev_b
    ra = lm.promote_champion("features_only", evaluation_id=ev_a)
    assert ra["ok"] is False and ra["code"] == "stale_evaluation" and _no_model_written(st)
    rb = lm.promote_champion("features_only", evaluation_id=ev_b)
    assert rb["ok"] is True
    # B 採用後現任改變 → A 再拿舊評估點一次，仍被拒（不會沿用舊評估覆寫）
    vid = st.box[lm.CHAMPION_KEY]["version_id"]
    ra2 = lm.promote_champion("features_only", evaluation_id=ev_a)
    assert ra2["ok"] is False
    assert st.box[lm.CHAMPION_KEY]["evaluation_id"] == ev_b and st.box[lm.CHAMPION_KEY]["version_id"] == vid


# ═══════════════════════ M07 ═══════════════════════
def test_m07_same_version_reopen_is_one_disclosure(monkeypatch):
    st = _MemStore()
    _setup(monkeypatch, st, _rows_half())
    a = lm.run_challengers()["m03"]
    b = lm.run_challengers()["m03"]
    assert a["attempts"] == 1 and b["attempts"] == 2                     # 查看次數照實累計
    assert a["disclosure"]["recorded"] is True and b["disclosure"]["recorded"] is True
    assert b["disclosure"]["n_versions"] == 1                             # 同一資料版本只算一個揭露事件
    assert b["disclosure"]["this_version_views"] == 2


def test_m07_data_roll_adds_disclosure_event(monkeypatch):
    st = _MemStore()
    box = _setup(monkeypatch, st, _rows_half())
    lm.run_challengers()
    box["rows"] = _rows_half(days=51)                                    # 多一天＝新資料版本
    m = lm.run_challengers()["m03"]
    assert m["disclosure"]["n_versions"] == 2 and m["disclosure"]["this_version_views"] == 1
    ev = st.box[lm._M03_ATTEMPTS_KEY]["events"]
    assert [e["last_decision_date"] for e in ev] == ["2026-04-20", "2026-04-21"]


def test_m07_record_write_failure_then_retry(monkeypatch):
    st = _MemStore(write_fail={lm._M03_ATTEMPTS_KEY})
    _setup(monkeypatch, st, _rows_half())
    m = lm.run_challengers()["m03"]
    assert m["disclosure"]["recorded"] is False and m["attempts"] is None   # 不假裝記到了
    st.write_fail.clear()                                                 # 重試
    m2 = lm.run_challengers()["m03"]
    assert m2["disclosure"]["recorded"] is True and m2["disclosure"]["n_versions"] == 1


def test_m07_read_error_does_not_reset_history(monkeypatch):
    st = _MemStore({lm._M03_ATTEMPTS_KEY: {"count": 7, "last_at": "2026-12-01 10:00:00"}},
                   read_error={lm._M03_ATTEMPTS_KEY})
    _setup(monkeypatch, st, _rows_half())
    m = lm.run_challengers()["m03"]
    assert st.box[lm._M03_ATTEMPTS_KEY]["count"] == 7                      # 讀不到時不覆寫成 1
    assert m["disclosure"]["recorded"] is False and m["attempts"] is None


def test_m07_legacy_ranking_does_not_read_new_sealed_segment(monkeypatch):
    st = _MemStore()
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _rows_strong())
    seen = []
    orig = lm._eval_config

    def spy(ds, *a, **k):
        seen.append(max(d for d in ds["bar_dates"] if d))
        return orig(ds, *a, **k)
    monkeypatch.setattr(lm, "_eval_config", spy)
    out = lm.run_challengers()
    assert out["protocol_default"] == "m03_inner_dev_sealed_once"
    hold_first = out["m03"]["protocol"]["holdout_first"]
    assert seen and all(d < hold_first for d in seen)                    # 舊口徑只用 dev 段
    assert out["legacy_holdout_ranked"]["scope"] == "dev_only"


def test_m07_texts_say_data_was_viewed_before(monkeypatch):
    st = _MemStore()
    _setup(monkeypatch, st, _rows_half())
    m = lm.run_challengers()["m03"]
    assert "本輪只比較入選者與對照" in m["holdout_note"] and "過去已查看" in m["holdout_note"]
