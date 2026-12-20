"""2026-12-05 全系統稽核第 1 批 F-07：影子模型晉升關卡（只影響 shadow 平行評分，不影響即時訊號）。"""
import numpy as np

import learning_model as lm


class _Store:
    def __init__(self, init=None, fail_keys=()):
        self.box = dict(init or {})
        self.fail_keys = set(fail_keys)

    def read_meta(self, k):
        return ("ok", self.box[k]) if k in self.box else ("missing", None)

    def get_meta(self, k, default=None):
        return self.box.get(k, default)

    def set_meta(self, k, v):
        if k in self.fail_keys:
            return False
        self.box[k] = v
        return True


def _patch_promote(monkeypatch, store, recommended):
    import state_store
    monkeypatch.setattr(state_store, "store", store)
    cid = lm._COMPETITION_CONFIGS[0]["id"]
    monkeypatch.setattr(lm, "run_challengers", lambda: {
        "ok": True, "gates_ok": True, "recommendation": {"promote": recommended, "reason": "r"},
        "entries": [{"id": cid, "dev_auc": 0.6}], "n_holdout": 50, "baseline_holdout_auc": 0.55, "m03": {}})
    monkeypatch.setattr(lm, "build_dataset", lambda: {"ok": True, "parsed": [], "y": [], "score": [], "rmult": [], "n": 100})
    monkeypatch.setattr(lm, "_walkforward_eval", lambda *a, **k: {
        "cols": ["x"], "mean": np.array([0.0]), "std": np.array([1.0]), "w": np.array([0.5]), "b": 0.1})
    return cid


def test_promote_rejects_config_that_is_not_recommended(monkeypatch):
    st = _Store()
    cid = _patch_promote(monkeypatch, st, recommended=None)        # 封存段沒贏 → 不推薦任何設定
    out = lm.promote_champion(cid)
    assert out["ok"] is False and "不是本次評估推薦" in out["reason"]
    assert lm.META_KEY not in st.box and lm.CHAMPION_KEY not in st.box


def _ok_eval(cid):
    """12/20 M01/M05：可採用的評估要帶 promotable、evaluation_id、資料版本與現任指紋（與目前替身狀態一致）。"""
    ds = lm.build_dataset()
    return {"ok": True, "gates_ok": True, "promotable": True, "recommendation": {"promote": cid, "reason": "r"},
            "entries": [{"id": cid}], "n_holdout": 50, "baseline_holdout_auc": 0.55, "m03": {},
            "evaluation_id": "ev_t",
            "evaluation": {"data_version": lm._data_version(ds),
                           "incumbent_fingerprint": lm._read_incumbent()["fingerprint"]}}


def test_promote_writes_both_when_recommended(monkeypatch):
    st = _Store()
    cid = _patch_promote(monkeypatch, st, recommended=None)
    ev = _ok_eval(cid)
    monkeypatch.setattr(lm, "run_challengers", lambda: ev)
    out = lm.promote_champion(cid, evaluation_id="ev_t")
    assert out["ok"] is True and st.box[lm.CHAMPION_KEY]["config_id"] == cid and st.box[lm.META_KEY]["w"] == [0.5]


def test_promote_restores_model_when_champion_write_fails(monkeypatch):
    old = {"keys": ["old"], "w": [9.0]}
    st = _Store({lm.META_KEY: old}, fail_keys={lm.CHAMPION_KEY})
    cid = _patch_promote(monkeypatch, st, recommended=None)
    ev = _ok_eval(cid)
    monkeypatch.setattr(lm, "run_challengers", lambda: ev)
    out = lm.promote_champion(cid, evaluation_id="ev_t")
    assert out["ok"] is False and "已還原" in out["reason"]
    assert st.box[lm.META_KEY] == old                               # 權重回到舊模型，和中繼資料一致


def test_train_does_not_overwrite_adopted_champion():
    src = open(lm.__file__, encoding="utf-8").read()
    body = src[src.index("def train_and_eval"):src.index("def load_champion")]
    i = body.index("if persist:")
    seg = body[i:i + 1500]
    assert "store.read_meta(CHAMPION_KEY)" in seg and "不覆寫" in seg
    assert seg.index("read_meta(CHAMPION_KEY)") < seg.index("store.set_meta(META_KEY")
