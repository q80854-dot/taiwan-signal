"""暖啟動勝率模型 learning_model（合成資料驗證，不連 DB）。

驗證：AUC 計算正確、資料不足時回 insufficient（不硬給結論）、
可辨識的特徵能訓練出 AUC 明顯>0.5 的模型、score_features 能用存下的模型評分。
"""
import json
import numpy as np
import pytest

import learning_model as lm


def test_auc_perfect_and_reversed():
    y = np.array([0, 0, 1, 1])
    assert lm._auc(np.array([0.1, 0.2, 0.8, 0.9]), y) == 1.0
    assert lm._auc(np.array([0.9, 0.8, 0.2, 0.1]), y) == 0.0
    assert lm._auc(np.array([1, 1, 1, 1]), y) == 0.5          # 全同分 → 0.5


def test_insufficient_data(monkeypatch):
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": [{"score": 1, "r_multiple": 0.5, "kind": "candidate",
                                               "features": "{}"}] * 10)
    out = lm.train_and_eval()
    assert out["ok"] is False and out["reason"] == "insufficient"


def _synth_rows(n=800, seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for _ in range(n):
        x = float(rng.standard_normal())                     # 可預測特徵
        noise = float(rng.standard_normal())
        rm = x + 0.3 * noise                                 # 淨 R 由 x 主導 → y=(rm>0) 可學
        score = x * 0.9 + 0.5 * float(rng.standard_normal())  # 規則分數（基準）
        rows.append({"score": score, "r_multiple": rm, "kind": "candidate",
                     "features": json.dumps({"f1": x, "f2": float(rng.standard_normal())})})
    return rows


def test_train_beats_coin_flip_and_reports_baseline(monkeypatch):
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _synth_rows())
    out = lm.train_and_eval(persist=False)
    assert out["ok"] and out["n"] == 800
    assert out["model_auc"] is not None and out["model_auc"] > 0.75     # 可預測特徵 → 明顯優於 0.5
    assert out["baseline_auc_rule_score"] is not None                   # 有算規則分數基準
    assert len(out["deciles"]) == 10 and out["top_features"]
    # 十分位應單調大致遞增（最高分組勝率 > 最低分組）
    assert out["deciles"][-1]["win_rate"] > out["deciles"][0]["win_rate"]


def test_time_series_walkforward_no_leakage(monkeypatch):
    # ★ F-06：評估須為時間序列 walk-forward，且最早一段只做訓練（不進驗證），
    # 因此被評估的樣本數 n_eval 必定小於總樣本數 n（代表沒有把全部樣本都拿來「自評」）。
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _synth_rows(n=800))
    out = lm.train_and_eval(persist=False)
    assert out["eval_method"] == "time_series_walkforward"
    assert 0 < out["n_eval"] < out["n"]
    assert out["brier"] is not None and 0.0 <= out["brier"] <= 1.0


class _MemStore:
    def __init__(self): self.box = {}
    def read_meta(self, k): return ("ok", self.box[k]) if k in self.box else ("missing", None)
    def get_meta(self, k, default=None): return self.box.get(k, default)
    def set_meta(self, k, v): self.box[k] = v; return True


def test_competition_ranks_and_rule_baseline(monkeypatch):
    # Phase 2：多模型競賽——同一批資料跑多種設定、產出排名；規則基準也是其中一個參賽者
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _synth_rows(n=800))
    out = lm.run_competition()
    assert out["ok"] and len(out["entries"]) == len(lm._COMPETITION_CONFIGS)
    assert all(e["rank"] is None and e["eval_method"] == "time_series_walkforward" for e in out["entries"])   # 1/2：沒有日期可切分的只供參考，不給名次
    aucs = [e["model_auc"] for e in out["entries"]]
    assert aucs[0] >= aucs[-1]                                        # 第一名不低於最後一名
    assert out["baseline_auc_rule_score"] is not None
    assert any(e["id"] == "rule_only" for e in out["entries"])        # 規則基準有參賽


def test_model_version_history(monkeypatch):
    # Phase 2：模型版本管理——每次 persist 訓練就追加版本，可列出與排行
    import state_store
    mem = _MemStore()
    monkeypatch.setattr(state_store, "store", mem)
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _synth_rows(n=800))
    lm.train_and_eval(persist=True)
    lm.train_and_eval(persist=True)
    listing = lm.list_model_versions()
    assert listing["ok"] and listing["count"] == 2
    assert listing["versions"][0]["version"] == 1 and listing["versions"][1]["version"] == 2
    # 排行榜依 AUC 由高到低
    lb = listing["leaderboard"]
    assert all(lb[i]["model_auc"] >= lb[i + 1]["model_auc"] for i in range(len(lb) - 1))


def test_explain_signal_contributions(monkeypatch):
    # Phase 2：AI 決策解釋——高 f1＋高 score 應給高勝率，且 f1 貢獻為正
    import state_store
    mem = _MemStore()
    monkeypatch.setattr(state_store, "store", mem)
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _synth_rows(n=800))
    lm.train_and_eval(persist=True)
    ex = lm.explain_signal({"f1": 2.0, "f2": 0.0}, score=1.8)
    assert ex is not None and 0.0 <= ex["prob"] <= 1.0 and ex["prob"] > 0.5
    f1 = next(c for c in ex["contributions"] if c["feature"] == "f1")
    assert f1["contribution"] > 0


def _synth_rows_dated(n=800, seed=5, days=120):
    import datetime as dt
    rng = np.random.default_rng(seed)
    base = dt.date(2026, 6, 1)
    rows = []
    for i in range(n):
        x = float(rng.standard_normal())
        rm = x + 0.3 * float(rng.standard_normal())
        off = int(i * days / n)
        rows.append({"bar_date": (base + dt.timedelta(days=off)).isoformat(),
                     "exit_date": (base + dt.timedelta(days=off + 3)).isoformat(),
                     "score": x * 0.9 + 0.5 * float(rng.standard_normal()),
                     "r_multiple": rm, "kind": "candidate", "features": json.dumps({"f1": x})})
    return rows


def test_challengers_insufficient_blocks_promote(monkeypatch):
    # B：單一日期（無行情多樣性）→ 資料關卡不過，不建議晉升
    import state_store
    monkeypatch.setattr(state_store, "store", _MemStore())
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _synth_rows())      # 無 bar_date → holdout 交易日=0
    out = lm.run_challengers()
    assert out["ok"] and out["gates_ok"] is False
    assert out["recommendation"]["promote"] is None
    assert out["protocol_default"] == "legacy_holdout_ranked"   # 無日期 → m03 不可用、誠實退回


def test_challengers_with_dates_ranks_and_gates(monkeypatch):
    # B：跨多個交易日 → 通過資料關卡；2026-11-12 切換後主口徑＝m03（內層 dev 排名）
    import state_store
    monkeypatch.setattr(state_store, "store", _MemStore())
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _synth_rows_dated(n=800, days=120))
    out = lm.run_challengers()
    assert out["ok"] and out["gates_ok"] is True
    assert out["protocol_default"] == "m03_inner_dev_sealed_once"
    assert out["n_holdout"] >= lm.MIN_HOLDOUT and out["holdout_days"] >= lm.MIN_HOLDOUT_DAYS
    assert len(out["entries"]) == len(lm._COMPETITION_CONFIGS)
    ranks = [e["rank"] for e in out["entries"]]
    assert ranks == list(range(1, len(ranks) + 1))
    aucs = [e["dev_auc"] for e in out["entries"] if e["dev_auc"] is not None]
    assert aucs == sorted(aucs, reverse=True)      # dev AUC 由高到低（選模排名）
    assert "promote" in out["recommendation"]
    # 舊口徑降為對照、仍誠實保留
    lg = out["legacy_holdout_ranked"]
    laucs = [e["holdout_auc"] for e in lg["entries"] if e["holdout_auc"] is not None]
    assert laucs == sorted(laucs, reverse=True)


def test_promote_refused_when_gates_fail(monkeypatch):
    # B：資料關卡未過時，手動晉升也會被拒（守「不要資訊錯誤」）
    import state_store
    monkeypatch.setattr(state_store, "store", _MemStore())
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _synth_rows())
    out = lm.promote_champion("rule_feats_l2_1")
    assert out["ok"] is False and "關卡" in out["reason"]


def test_month_feature_excluded(monkeypatch):
    # ★ 2026-11-04：month 屬薄資料下的「背時間」過擬合來源，須被排除，不得進入模型特徵
    assert "month" in lm._EXCLUDE_KEYS
    rng = np.random.default_rng(3)

    def _rows(direction="buy"):
        rows = []
        for i in range(800):
            x = float(rng.standard_normal())
            rows.append({"bar_date": "2026-10-01", "score": x,
                         "r_multiple": x + 0.3 * float(rng.standard_normal()),
                         "kind": "candidate",
                         "features": json.dumps({"f1": x, "month": 10, "dow": i % 5})})
        return rows
    monkeypatch.setattr(lm, "_rows", _rows)
    ds = lm.build_dataset()
    assert ds["ok"]
    assert all("month" not in f for f, _ in ds["parsed"])          # 不在特徵集
    out = lm.train_and_eval(persist=False)
    assert all(t["feature"] != "month" for t in out["top_features"])  # 不在模型係數


def test_persist_and_score_features(monkeypatch):
    saved = {}
    import state_store
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _synth_rows(seed=1))
    # set_meta 依正式契約回傳是否成功；read_meta 回 (狀態, 值)（2026-12-05 F-07：寫入前會先看有沒有 champion）
    monkeypatch.setattr(state_store.store, "set_meta", lambda k, v: saved.__setitem__(k, v) or True)
    monkeypatch.setattr(state_store.store, "get_meta", lambda k: saved.get(k))
    monkeypatch.setattr(state_store.store, "read_meta", lambda k: ("ok", saved[k]) if k in saved else ("missing", None))
    # 12/20 M06：訓練寫入改走交易式寫入（寫入當下確認沒有 champion），替身一併接到 saved
    monkeypatch.setattr(state_store.store, "write_metas_atomic",
                        lambda items, expect=None: (saved.update(items) or "ok")
                        if not any(saved.get(k) != v for k, v in (expect or {}).items()) else "conflict")
    out = lm.train_and_eval(persist=True)
    assert out.get("persisted") is True and lm.META_KEY in saved
    # 用存下的模型評分：高 f1 應給高勝率、低 f1 應給低勝率
    p_hi = lm.score_features({"f1": 2.0, "f2": 0.0}, score=1.8)
    p_lo = lm.score_features({"f1": -2.0, "f2": 0.0}, score=-1.8)
    assert p_hi is not None and p_lo is not None and p_hi > p_lo
