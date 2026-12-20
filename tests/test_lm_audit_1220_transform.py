"""2026-12-20 外部審查 M02／M03／M08（影子學習模型，離線合成資料）。

- M02：驗證用訓練段中位數補缺值，但已存模型的評分與解釋改用平均值 → 同一筆缺值資料兩邊機率不同。
       修正後模型保存特徵順序、補值、平均、標準差與轉換版本，驗證／評分／解釋共用同一轉換；
       舊權重缺補值資訊時標 legacy，不拿今天的資料重建舊中位數。
- M03：auc_lift 改在「模型與規則都有值」的交集上算；另列全樣本 AUC、配對筆數、缺失率、類別分布；
       交集只有一個類別時 lift＝None（畫面顯示「—」）。
- M08：日期折分每列重建集合；改成每折建一次，1 千與 1 萬筆合成資料的折分索引、隔離數、AUC 與舊版完全一致。
"""
import datetime as dt
import json

import numpy as np
import pytest

import learning_model as lm
import state_store


class _MemStore:
    def __init__(self, init=None): self.box = dict(init or {})
    def read_meta(self, k): return ("ok", json.loads(json.dumps(self.box[k]))) if k in self.box else ("missing", None)
    def get_meta(self, k, default=None): return json.loads(json.dumps(self.box[k])) if k in self.box else default
    def set_meta(self, k, v): self.box[k] = json.loads(json.dumps(v)); return True


def _rows_edge(n=600, seed=3):
    """常數欄、極端偏態欄（30% 缺）、常態欄（少一欄的情況：15% 缺）、規則分數 20% 缺。"""
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        x = float(rng.standard_normal())
        f = {"f_const": 5.0}
        if rng.random() > 0.3:
            f["f_skew"] = float(np.exp(3.0 * rng.standard_normal()))
        if rng.random() > 0.15:
            f["f_norm"] = x
        score = x * 0.8 + 0.5 * float(rng.standard_normal()) if rng.random() > 0.2 else None
        d = dt.date(2026, 1, 1) + dt.timedelta(days=i * 150 // n)
        rows.append({"bar_date": d.isoformat(), "exit_date": (d + dt.timedelta(days=3)).isoformat(), "score": score,
                     "r_multiple": x + 0.4 * float(rng.standard_normal()), "kind": "candidate",
                     "features": json.dumps(f)})
    return rows


def _expected_probs(m, ds):
    """用「訓練段（全資料）中位數補值＋同一組平均／標準差」的驗證路徑算每列機率。"""
    keys = [k for k in m["keys"] if k != "score"]
    use_score = "score" in m["keys"]
    med, score_med = lm._fit_prep(ds["parsed"], keys, use_score)
    X, cols = lm._build_X(ds["parsed"], keys, use_score, med, score_med)
    assert cols == m["keys"]
    Z, _, _ = lm._standardize(X, np.array(m["mean"]), np.array(m["std"]))
    return lm._sigmoid(Z @ np.array(m["w"]) + float(m["b"])), med, score_med


# ═══════════════════════ M02 ═══════════════════════
def test_m02_review_example_missing_value_uses_training_median(monkeypatch):
    """審查數字：訓練 [1,1,10]、中位數 1、平均 4、權重 1、截距 0 → 缺值輸入應得 0.33023845（不是 0.5）。"""
    parsed = [({"f": 1.0}, None), ({"f": 1.0}, None), ({"f": 10.0}, None)]
    prep, Z = lm._fit_transform(parsed, ["f"], False)
    m = lm._model_payload(prep, np.array([1.0]), 0.0)
    m = json.loads(json.dumps(m))                                         # 模擬存進資料庫再讀回
    p_missing = lm.prob_with_model(m, {})
    assert abs(p_missing - 0.33023845) < 1e-8
    assert abs(lm.prob_with_model(m, {"f": 1.0}) - p_missing) < 1e-12     # 補值＝中位數 1


def test_m02_saved_model_matches_validation_transform(monkeypatch):
    """保存前後（訓練→寫入→讀回→評分）每列機率誤差 ≤1e-8：常數欄、偏態欄、缺欄、分數缺值、空特徵都含。"""
    mem = _MemStore()
    monkeypatch.setattr(state_store, "store", mem)
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _rows_edge())
    out = lm.train_and_eval(persist=True)
    assert out["persisted"] is True
    m = lm.load_champion()
    ds = lm.build_dataset()
    exp, med, score_med = _expected_probs(m, ds)
    got = np.array([lm.prob_with_model(m, f, s) for f, s in ds["parsed"]])
    assert np.max(np.abs(got - exp)) <= 1e-8
    # 空特徵、少一欄、分數缺值
    for feat, sc in (({}, None), ({"f_norm": 0.3}, None), ({"f_skew": 1e6, "f_const": 5.0}, 0.2)):
        p = lm.prob_with_model(m, feat, sc)
        X, _ = lm._build_X([({k: v for k, v in feat.items()}, sc)],
                           [k for k in m["keys"] if k != "score"], "score" in m["keys"], med, score_med)
        Z, _, _ = lm._standardize(X, np.array(m["mean"]), np.array(m["std"]))
        e = float(lm._sigmoid(Z @ np.array(m["w"]) + float(m["b"]))[0])
        assert abs(p - e) <= 1e-8
    # 解釋與評分用同一轉換
    ex = lm.explain_signal({"f_norm": 0.3}, None)
    assert abs(ex["prob"] - round(lm.prob_with_model(m, {"f_norm": 0.3}, None), 4)) < 1e-12
    assert ex["transform_version"] == lm.TRANSFORM_VERSION and ex.get("legacy") is False


def test_m02_model_object_carries_transform(monkeypatch):
    mem = _MemStore()
    monkeypatch.setattr(state_store, "store", mem)
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _rows_edge())
    lm.train_and_eval(persist=True)
    m = mem.box[lm.META_KEY]
    assert m["feature_order"] == m["keys"]
    assert len(m["impute"]) == len(m["keys"]) == len(m["mean"]) == len(m["std"])
    assert m["transform_version"] == lm.TRANSFORM_VERSION
    i = m["keys"].index("f_const")
    assert m["std"][i] == 1.0                                              # 常數欄標準差以 1 代替，不除以 0


def test_m02_legacy_weights_marked_not_rebuilt(monkeypatch):
    legacy = {"keys": ["f1", "score"], "mean": [0.5, 1.0], "std": [2.0, 1.0], "w": [0.7, 0.2], "b": -0.1,
              "trained_at": "2026-11-20 10:00:00"}
    mem = _MemStore({lm.META_KEY: legacy})
    monkeypatch.setattr(state_store, "store", mem)
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": pytest.fail("legacy 模型不可拿今天的資料重建中位數"))
    ex = lm.explain_signal({}, None)
    assert ex["legacy"] is True and ex["transform_version"] == "legacy_mean_impute"
    assert abs(lm.prob_with_model(legacy, {}) - float(lm._sigmoid(-0.1))) < 1e-12   # 行為照舊（平均補值）
    assert mem.box[lm.META_KEY] == legacy                                  # 不改寫舊權重


# ═══════════════════════ M03 ═══════════════════════
def test_m03_review_example_paired_auc():
    y = np.array([1, 0, 1, 0])
    model = np.array([0.9, 0.8, 0.6, 0.7])
    rule = np.array([0.9, 0.8, np.nan, np.nan])
    st = lm._paired_auc(model, rule, y)
    assert st["model_auc_all"] == 0.5
    assert st["model_auc_paired"] == 1.0 and st["rule_auc_paired"] == 1.0
    assert st["auc_lift"] == 0.0                                           # 不是 0.5−1.0
    assert st["n_paired"] == 2 and st["n_model"] == 4
    assert st["rule_missing_rate"] == 0.5
    assert st["paired_pos"] == 1 and st["paired_neg"] == 1


def test_m03_single_class_intersection_lift_none():
    y = np.array([1, 0, 1, 0])
    st = lm._paired_auc(np.array([0.9, 0.8, 0.6, 0.7]), np.array([0.9, np.nan, 0.3, np.nan]), y)
    assert st["n_paired"] == 2 and st["paired_neg"] == 0
    assert st["auc_lift"] is None and st["rule_auc_paired"] is None


def test_m03_train_reports_paired_lift(monkeypatch):
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _rows_edge())
    out = lm.train_and_eval(persist=False)
    pr = out["auc_pairing"]
    assert pr["n_paired"] < out["n_eval"]                                  # 規則分數有缺 → 交集較小
    assert 0 < pr["rule_missing_rate"] < 1
    assert out["auc_lift"] == round(pr["model_auc_paired"] - pr["rule_auc_paired"], 4)
    assert out["model_auc"] == round(pr["model_auc_all"], 4)               # 另列模型全樣本 AUC
    c = lm.run_competition()
    for e in c["entries"]:
        assert "auc_pairing" in e
        p = e["auc_pairing"]
        if p["auc_lift"] is not None:
            assert e["auc_lift"] == round(p["auc_lift"], 4)


# ═══════════════════════ M08 ═══════════════════════
def _old_split(tr_all, ek, eo, cut):
    """2026-12-20 前的寫法（逐列重建集合），只當對照基準。"""
    tr_q = [i for i in tr_all if not ek[i] or eo[i] is None]
    tr_p = [i for i in tr_all if i not in set(tr_q) and (cut is None or eo[i] >= cut)]
    tr = [i for i in tr_all if i not in set(tr_q) and i not in set(tr_p)]
    return tr, tr_p, tr_q


def _dated_data(n, seed=9):
    rng = np.random.default_rng(seed)
    base = dt.date(2025, 1, 1)
    n_days = max(30, n // 25)
    parsed, y, sc, rm, bd, ed, ek = [], [], [], [], [], [], []
    for i in range(n):
        d = base + dt.timedelta(days=int(i * n_days / n))
        x = float(rng.standard_normal())
        parsed.append(({"f1": x, "f2": float(rng.standard_normal())}, x + float(rng.standard_normal())))
        y.append(1.0 if x + 0.5 * rng.standard_normal() > 0 else 0.0)
        sc.append(parsed[-1][1]); rm.append(x)
        bd.append(d.isoformat())
        hold = int(rng.integers(1, 30))                                     # 有些標籤很晚才成熟 → purge
        ed.append((d + dt.timedelta(days=hold)).isoformat())
        ek.append(bool(rng.random() > 0.05))                                # 5% 實現日不可靠 → 隔離
    return parsed, np.array(y), np.array(sc), np.array(rm), bd, ed, ek


@pytest.mark.parametrize("n", [1000, 10000])
def test_m08_fold_split_identical_to_old(n, monkeypatch):
    parsed, y, sc, rm, bd, ed, ek = _dated_data(n)
    calls = []
    orig = lm._dated_fold_split

    def both(tr_all, ek_, eo_, cut):
        new = orig(tr_all, ek_, eo_, cut)
        old = _old_split(tr_all, ek_, eo_, cut)
        calls.append(new == old)
        return new
    monkeypatch.setattr(lm, "_dated_fold_split", both)
    r_new = lm._walkforward_eval_dated(parsed, y, sc, rm, bd, ed, ek, k=5, embargo_days=3)
    assert len(calls) == 5 and all(calls)                                   # 每折 train／purged／quarantined 索引一致
    assert sum(f["n_purged"] for f in r_new["protocol"]["folds"]) > 0
    assert sum(f["n_quarantined"] for f in r_new["protocol"]["folds"]) > 0
    monkeypatch.setattr(lm, "_dated_fold_split", _old_split)
    r_old = lm._walkforward_eval_dated(parsed, y, sc, rm, bd, ed, ek, k=5, embargo_days=3)
    assert r_new["protocol"] == r_old["protocol"]                           # 隔離數、purge 數、日期範圍
    assert r_new["model_auc"] == r_old["model_auc"] and r_new["base_auc"] == r_old["base_auc"]
    assert r_new["brier"] == r_old["brier"] and r_new["deciles"] == r_old["deciles"]
