"""策略學習・暖啟動勝率模型（第一版，離線訓練、shadow-only）。

使用者要「像 AI 一樣不斷用資料模擬、從既有規則基礎(50-60%)再學」。這支用已累積的
shadow_signals（每筆訊號的特徵 JSON ＋ 實算淨 R）訓練一個「勝率」模型：

- 標籤 y = 1 若 r_multiple > 0（勝），否則 0。用系統已算好的淨 R，不另定義、不編造。
  ★ 2026-11-12（S-P0-06）正名：這是「Research 單次出場淨 R 為正」的模型（target="research"），
  不是正式分批出場的獲利模型。另提供 target="champion"：標籤＝Champion 分批淨 R>0，且只用
  已定案（champion_status='final'）的樣本、以 Champion 軌出場日為標籤實現日；尚未定案的暫估值
  一律不入訓練。champion 目標僅供評估對照，不覆寫已存的 shadow 模型。
- 特徵 = 訊號產生當下擷取的 features（純數值、覆蓋率≥門檻者）＋ 規則分數 score
  （把現有規則當成其中一個特徵＝暖啟動/先驗，不是從 0 學起）。
- 模型 = numpy 邏輯回歸（可解釋、輕量，不引入 sklearn 等重依賴，守住 Render 記憶體）。
- 評估 =（★ 2026-11-04 F-06 修正）時間序列 walk-forward（expanding window）交叉驗證：
  嚴格「只用較早樣本訓練、對較晚樣本預測」，且每個 fold 的補值、特徵選擇、標準化
  都只在該 fold 的訓練段 fit、驗證段只 transform；杜絕先前「隨機打亂 + 在全資料上
  先做前處理再切 fold」造成的未來資料洩漏（那會讓 AUC 系統性偏樂觀）。同時和「只用
  規則分數」的基準在同一批驗證樣本上比較是否真有提升，並附 Brier 分數與十分位勝率/平均 R。
- 嚴格守「不要資訊錯誤」：資料不足、分母異常、數值不合理一律回報 insufficient，不硬給結論；
  本模組只訓練、評估、把模型係數存進 meta，**完全不改動即時訊號**（之後要用也先 shadow 並行）。
"""
import hashlib
import json
import logging
import threading
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

META_KEY = "learning_model_v1"
MIN_SAMPLES = 400          # 低於此樣本數不訓練（避免過擬合、結論不穩）
MIN_COVERAGE = 0.6         # 特徵在樣本中出現比例低於此者不納入
# 明顯非預測特徵或會造成雜訊的鍵（文字類、識別類），排除
# ★ 2026-11-04：排除 month。本系統目前僅累積約 5 週資料，month 只取 2~3 個值、幾乎與時間軸
# 一一對應，模型會「背時間窗口」而非學規律——這是誠實評估（walk-forward 0.66 → 嚴格 holdout
# 0.41）落差的過擬合來源之一。weekday(dow) 每週重複、不是時間軸代理，暫予保留。
# 日後若累積到跨多年資料、month 才可能代表真正的季節性，再評估是否放回。
_EXCLUDE_KEYS = {"reject", "sector", "code", "ticker", "name", "direction", "kind", "month"}

# ★ 2026-12-20 審查 M02：模型物件保存「特徵順序＋補值（訓練段中位數）＋平均＋標準差＋轉換版本」，
# 驗證、影子評分、解釋共用同一轉換（_build_X＋_standardize）。舊權重沒有補值資訊者標 legacy，
# 照舊用平均補值，不拿今天的資料重建當時的中位數。
TRANSFORM_VERSION = "median_impute_zscore_v2"
LEGACY_TRANSFORM = "legacy_mean_impute"

# ★ 2026-12-20 審查 M05：評估編號的「程式版本」＝評估協定版本＋本檔內容雜湊（改程式就換編號，舊評估不可沿用）。
PROTOCOL_VERSION = "lm-eval-2026-12-31b"      # b：晉升另須 AUC 差的 95% 區間下緣 > 0（站主核准 OWNER-1231-QUANT7 B4）
try:
    with open(__file__, "rb") as _f:
        _CODE_VERSION = PROTOCOL_VERSION + "+" + hashlib.sha256(_f.read()).hexdigest()[:12]
except Exception:            # 讀不到原始檔時仍可運作，但版本只剩協定版本
    _CODE_VERSION = PROTOCOL_VERSION + "+unknown"


TARGETS = {
    "research": "Research 單次出場淨 R > 0（r_multiple；第一次觸價即出場，非正式分批出場）",
    "champion": "Champion 分批出場淨 R > 0（champion_r；僅已定案 final 樣本，與正式推播同一出場規則）",
}


def _rows(direction="buy", target="research"):
    """讀已結算、有淨 R 的 shadow 列：score / r_multiple / kind / features。
    ★ F-06：依 bar_date（訊號決策日）＋ created_at 由舊到新排序，提供時間序列評估所需的
    時間順序；排序在 SQL 完成，build_dataset 僅保留此順序。
    ★ 2026-11-08（多空標籤拆分／狀態分離）：只取 kind='candidate'（策略實際候選，不混
    rejected/control——它們的選擇機制不同，混入會污染標籤），且依 direction 分開（多方與空方
    報酬分布、動態相反，不可共用同一模型）。預設做多；空方樣本目前太少、不足以單獨建模。
    direction=None 時回全部方向（僅供研究檢視，不建議用於訓練）。"""
    import shadow
    where = "status='closed' AND r_multiple IS NOT NULL AND kind='candidate'"
    fill_cols = ", entry, stop, tp1, gap_pct, plan_fillable"
    cols = "id, created_at, bar_date, exit_date, score, r_multiple, kind, direction, features" + fill_cols
    if target == "champion":
        # ★ S-P0-06：標籤改用 Champion 分批淨 R，且只取已定案樣本；標籤實現日＝Champion 軌
        # 最後一腿出場日（不是 Research 的 exit_date，否則 purge 會低估標籤成熟時間）。
        where = ("status='closed' AND kind='candidate' AND champion_status='final' "
                 "AND champion_r IS NOT NULL")
        cols = ("id, created_at, bar_date, champion_exit_date AS exit_date, score, champion_r AS r_multiple, "
                "kind, direction, features" + fill_cols)
    params = []
    if direction:
        where += " AND direction=?"
        params.append(direction)
    # 12/26 階段 1：分批讀，每列當場把 features 縮成 build_dataset 會用的數值欄（鍵字串共用），不留原始 JSON
    out = []
    for r in shadow.iter_rows(cols, where, tuple(params)):
        r["fnum"] = _feat_nums(r.pop("features", None))
        r["fill"] = shadow.plan_fillable(r)          # 1/2：照正式規則能不能成交；None＝資料不足、無法判斷
        for c in ("entry", "stop", "tp1", "gap_pct", "plan_fillable"):
            r.pop(c, None)
        out.append(r)
    out.sort(key=lambda r: (r.get("bar_date") or "", r.get("created_at") or ""))
    return out


def _feat_nums(raw):
    """features（JSON 字串或 dict）→ 可用的數值特徵；解析失敗回空。"""
    import sys as _sys
    try:
        feats = json.loads(raw or "{}") if not isinstance(raw, dict) else raw
    except Exception:
        feats = {}
    if not isinstance(feats, dict):
        return {}
    fnum = {}
    for k, v in feats.items():
        if k in _EXCLUDE_KEYS:
            continue
        nv = _num(v)
        if nv is not None:
            fnum[_sys.intern(k)] = nv
    return fnum


def _num(v):
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    try:
        f = float(v)
        return f if np.isfinite(f) else None
    except Exception:
        return None


def build_dataset(direction="buy", target="research"):
    """回傳 {ok, parsed, y, score, rmult, n, direction} 或 {ok:False,...}（資料不足）。
    parsed：依時間由舊到新的 [(特徵字典, 規則分數), ...]（未填補、未標準化——前處理延後到
    各 fold 的訓練段才 fit，避免洩漏）；y：勝(1)/負(0)；score：規則分數；rmult：淨 R。
    ★ 2026-11-08：只用單一方向的候選（預設 buy），多空不混。"""
    if target not in TARGETS:
        return {"ok": False, "reason": "unknown_target", "n": 0, "direction": direction, "target": target}
    rows = _rows(direction) if target == "research" else _rows(direction, target)
    if len(rows) < MIN_SAMPLES:
        return {"ok": False, "reason": "insufficient", "n": len(rows), "direction": direction, "target": target}
    parsed, ys, scores, rmults, bar_dates, end_dates, end_known, fill = [], [], [], [], [], [], [], []
    for r in rows:
        rm = _num(r.get("r_multiple"))
        if rm is None:
            continue
        fnum = r["fnum"] if "fnum" in r else _feat_nums(r.get("features"))
        sc = _num(r.get("score"))
        parsed.append((fnum, sc))
        ys.append(1 if rm > 0 else 0)
        scores.append(sc if sc is not None else np.nan)
        rmults.append(rm)
        bar_dates.append((r.get("bar_date") or "")[:10])
        end_dates.append((r.get("exit_date") or r.get("bar_date") or "")[:10])   # 標籤實現日（持有到出場）
        # ★ 2026-11-11 M02：exit_date 缺時上行 fallback 成 bar_date 會低估標籤成熟時間。
        # 這裡誠實記錄「實現日是否可靠」——日期感知驗證（_walkforward_eval_dated）據此把
        # 缺實現日的樣本隔離出訓練段（quarantine），不冒充當日已成熟。加法式欄位、不影響既有路徑。
        end_known.append(bool(r.get("exit_date")))
        fill.append(r.get("fill"))
    n = len(parsed)
    if n < MIN_SAMPLES:
        return {"ok": False, "reason": "insufficient", "n": n, "direction": direction, "target": target}
    return {"ok": True, "target": target, "parsed": parsed, "y": np.array(ys, dtype=float),
            "score": np.array(scores, dtype=float), "rmult": np.array(rmults, dtype=float),
            "bar_dates": bar_dates, "end_dates": end_dates, "end_known": end_known, "fill": fill,
            "n": n, "direction": direction}


def fillable_subset(ds) -> dict:
    """2027-01-02（站主核准 OWNER-0102-RESEARCH）：同一份資料只留正式規則買得到的假想單，另成一份資料集。
    開盤已過目標 1 或已破停損的確定不會成交，排除；無法判斷的照計並列出筆數（和各研究報告的 fill-v2 同一規則）。
    回傳 {ok, n, n_excluded, n_unknown, ds}；原本那份資料與模型不變。"""
    flags = ds.get("fill") or [None] * ds["n"]
    idx = [i for i, f in enumerate(flags) if f is not False]
    info = {"n": len(idx), "n_excluded": len(flags) - len(idx), "n_unknown": sum(f is None for f in flags), "min_samples": MIN_SAMPLES}
    if len(idx) < MIN_SAMPLES:
        return dict(info, ok=False, reason="insufficient")
    return dict(info, ok=True, ds=_ds_subset(ds, idx))


def _eval_fillable(ds, k, l2) -> dict:
    """只含買得到的樣本，用同一套切分與設定重新訓練、驗證一次。只報告，不存模型、不進採用流程。"""
    try:
        sub = fillable_subset(ds)
        d = sub.pop("ds", None)
        if not sub["ok"]:
            return sub
        import shadow
        ev = _primary_eval(d, k, l2)
        r4 = lambda v: round(v, 4) if v is not None else None
        return dict(sub, fill_rule=shadow.FILL_RULE_VERSION, n_eval=ev["n_eval"], eval_method=ev["eval_method"],
                    win_base_rate=round(float(d["y"].mean()) * 100, 1), model_auc=r4(ev["model_auc"]),
                    baseline_auc_rule_score=r4(ev["base_auc"]), auc_lift=(_round_pairing(ev.get("pairing")) or {}).get("auc_lift"),
                    brier=ev["brier"], log_loss=ev.get("log_loss"), pr_auc=ev.get("pr_auc"), pr_auc_base_rate=ev.get("pr_auc_base_rate"))
    except Exception as e:
        logger.warning(f"可成交樣本評估失敗：{type(e).__name__}")
        return {"ok": False, "reason": "error"}


def _select_keys(parsed):
    """在「給定的樣本集合」（應只傳訓練段）上選覆蓋率夠的特徵鍵，並決定是否納入 score。
    只看特徵是否出現、不看標籤 y，不會造成標籤洩漏。"""
    n = len(parsed)
    if n == 0:
        return [], False
    cnt = {}
    scnt = 0
    for f, s in parsed:
        for k in f:
            cnt[k] = cnt.get(k, 0) + 1
        if s is not None:
            scnt += 1
    keys = sorted([k for k, c in cnt.items() if c / n >= MIN_COVERAGE])
    use_score = (scnt / n) >= MIN_COVERAGE
    return keys, use_score


def _fit_prep(parsed, keys, use_score):
    """在「訓練段」上計算中位數填補值（缺值用）。驗證段只會套用這些值、不重算。"""
    med = {}
    for k in keys:
        vals = [f[k] for f, _ in parsed if f.get(k) is not None]
        med[k] = float(np.median(vals)) if vals else 0.0
    svals = [s for _, s in parsed if s is not None]
    score_med = float(np.median(svals)) if (use_score and svals) else 0.0
    return med, score_med


def _build_X(parsed, keys, use_score, med, score_med):
    """用給定的鍵與（訓練段算出的）填補值，把樣本展成矩陣。回 (X, cols)。"""
    cols = list(keys) + (["score"] if use_score else [])
    X = np.zeros((len(parsed), len(cols)), dtype=float)
    for i, (f, s) in enumerate(parsed):
        for j, k in enumerate(keys):
            v = f.get(k)
            X[i, j] = v if v is not None else med[k]
        if use_score:
            X[i, len(keys)] = s if s is not None else score_med
    return X, cols


def _standardize(X, mean=None, std=None):
    if mean is None:
        mean = X.mean(axis=0)
    if std is None:
        std = X.std(axis=0)
    std = np.where(std < 1e-9, 1.0, std)
    return (X - mean) / std, mean, std


def _fit_transform(rows, keys, use_score):
    """★ M02：在「給定的訓練段」上擬合轉換（中位數補值＋標準化），回 (prep, 標準化後矩陣)。
    與各折驗證用的是同一組函式（_fit_prep／_build_X／_standardize），數值逐位相同。"""
    med, score_med = _fit_prep(rows, keys, use_score)
    X, cols = _build_X(rows, keys, use_score, med, score_med)
    Z, mean, std = _standardize(X)
    return {"keys": list(keys), "use_score": bool(use_score), "med": med, "score_med": score_med,
            "cols": cols, "mean": mean, "std": std}, Z


def _model_payload(prep, w, b, **extra) -> dict:
    """★ M02：把轉換與係數包成可存進 meta 的模型物件。keys 與 feature_order 相同（保留 keys 讓舊讀者照常運作）；
    std 是 _standardize 處理過（常數欄以 1 代替）的值。"""
    cols = list(prep["cols"])
    impute = [float(prep["med"][k]) for k in prep["keys"]] + ([float(prep["score_med"])] if prep["use_score"] else [])
    d = {"keys": cols, "feature_order": list(cols), "impute": impute,
         "mean": [float(v) for v in prep["mean"]], "std": [float(v) for v in prep["std"]],
         "w": [float(v) for v in w], "b": float(b), "transform_version": TRANSFORM_VERSION}
    d.update(extra)
    return d


def _vectorize(m: dict, feat: dict, score=None):
    """★ M02：用模型物件保存的轉換把一筆特徵展成 (原始值 x, 標準化 z, 轉換版本, 是否 legacy)。
    新模型照訓練段中位數補值（與驗證同一轉換）；舊模型（沒有補值資訊）照舊用平均補值並標 legacy。"""
    keys = list(m["keys"])
    mean = np.array(m["mean"], dtype=float)
    std = np.array(m["std"], dtype=float)
    imp = m.get("impute")
    if m.get("transform_version") == TRANSFORM_VERSION and isinstance(imp, list) and len(imp) == len(keys):
        use_score = bool(keys) and keys[-1] == "score"
        fkeys = keys[:-1] if use_score else keys
        if "score" in fkeys:
            raise ValueError("模型特徵順序不合預期（score 不在最後）")
        fnum = {}
        for k in fkeys:
            v = _num((feat or {}).get(k))
            if v is not None:
                fnum[k] = v
        med = {k: float(imp[j]) for j, k in enumerate(fkeys)}
        smed = float(imp[-1]) if use_score else 0.0
        X, _ = _build_X([(fnum, _num(score))], fkeys, use_score, med, smed)
        Z, _, _ = _standardize(X, mean, std)
        return X[0], Z[0], TRANSFORM_VERSION, False
    std = np.where(std < 1e-9, 1.0, std)
    x = np.zeros(len(keys))
    for j, k in enumerate(keys):
        v = _num(score) if k == "score" else _num((feat or {}).get(k))
        x[j] = v if v is not None else mean[j]      # legacy：缺值用訓練均值（標準化後≈0）
    return x, (x - mean) / std, LEGACY_TRANSFORM, True


def _sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def _fit_logreg(X, y, l2=1.0, lr=0.2, iters=600):
    """標準化後的 X（不含截距）訓練邏輯回歸，回 (w, b)。簡單批次梯度下降＋L2。"""
    n, d = X.shape
    w = np.zeros(d); b = 0.0
    if l2 > 0:                       # 12/31：正則很強而筆數少時步長過大會發散；l2 ≤ 3 時此式不生效，結果與原本相同
        lr = min(lr, n / l2)
    for _ in range(iters):
        p = _sigmoid(X @ w + b)
        g = p - y
        gw = X.T @ g / n + l2 * w / n
        gb = g.mean()
        w -= lr * gw; b -= lr * gb
    return w, b


CONVERGED_GRAD = 1e-3


def _grad_max(X, y, w, b, l2):
    """訓練停下時還剩多大的梯度（最大絕對值）；大於 CONVERGED_GRAD 代表固定步數還沒收斂。只揭露，不改訓練。"""
    g = _sigmoid(X @ w + b) - y
    n = len(y)
    return float(max(np.abs(X.T @ g / n + l2 * w / n).max(initial=0.0), abs(g.mean())))


def _auc(scores, y):
    """rank-based AUC（Mann–Whitney）；忽略 NaN。無正負樣本回 None。"""
    s = np.asarray(scores, dtype=float); y = np.asarray(y)
    m = np.isfinite(s)
    s, y = s[m], y[m]
    pos, neg = s[y == 1], s[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return None
    order = np.argsort(s, kind="mergesort")
    ranks = np.empty(len(s)); ranks[order] = np.arange(1, len(s) + 1)
    # 平手取平均秩
    _, inv, cnt = np.unique(s, return_inverse=True, return_counts=True)
    sumr = np.zeros(len(cnt)); np.add.at(sumr, inv, ranks)
    ranks = (sumr / cnt)[inv]
    auc = (ranks[y == 1].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))
    return float(auc)


def _log_loss(p, y, eps=1e-15):
    """★ 2026-12-21 二元 log loss（交叉熵，越低越好）；機率夾在 [eps, 1−eps] 避免無限大。只報告、不進晉升閘門。"""
    p = np.asarray(p, dtype=float); y = np.asarray(y, dtype=float)
    m = np.isfinite(p) & np.isfinite(y)
    if not m.any():
        return None
    p = np.clip(p[m], eps, 1 - eps); y = y[m]
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def _pr_auc(scores, y):
    """★ 2026-12-21 PR-AUC（平均精確度 AP＝Σ(R_k − R_{k−1})·P_k；同分視為同一門檻）。隨機基準＝正例比例。
    沒有正例回 None。只報告、不進晉升閘門。"""
    s = np.asarray(scores, dtype=float); y = np.asarray(y, dtype=float)
    m = np.isfinite(s) & np.isfinite(y)
    s, y = s[m], y[m]
    n_pos = float((y == 1).sum())
    if n_pos == 0 or len(s) == 0:
        return None
    order = np.argsort(-s, kind="mergesort")
    s, y = s[order], y[order]
    tp = np.cumsum(y == 1); k = np.arange(1, len(s) + 1)
    last = np.r_[s[1:] != s[:-1], True]                 # 每個門檻（同分組）的最後一個位置
    tp, k = tp[last], k[last]
    prec = tp / k
    rec = tp / n_pos
    d_rec = np.diff(np.r_[0.0, rec])
    return float(np.sum(d_rec * prec))


def _prob_metrics(p, y, rule=None) -> dict:
    """log loss、PR-AUC（模型），以及規則分數的 PR-AUC 與隨機基準（正例比例）。"""
    p = np.asarray(p, dtype=float); y = np.asarray(y, dtype=float)
    ll = _log_loss(p, y); pa = _pr_auc(p, y)
    out = {"log_loss": round(ll, 4) if ll is not None else None,
           "pr_auc": round(pa, 4) if pa is not None else None,
           "pr_auc_base_rate": round(float(y.mean()), 4) if len(y) else None}
    if rule is not None:
        rp = _pr_auc(rule, y)
        out["base_pr_auc"] = round(rp, 4) if rp is not None else None
    return out


def _paired_auc(model, rule, y) -> dict:
    """★ 2026-12-20 審查 M03：模型與規則基準的 AUC 要在「兩者都有值」的同一批樣本上比。
    auc_lift＝交集上的模型 AUC − 交集上的規則 AUC；另列模型全樣本 AUC、配對筆數、規則缺失率、交集類別分布。
    交集只有一個類別（全勝或全負）時 AUC 不可定義 → lift 為 None（畫面顯示「—」）。"""
    m = np.asarray(model, dtype=float)
    r = np.asarray(rule, dtype=float)
    yy = np.asarray(y)
    mv = np.isfinite(m)
    pv = mv & np.isfinite(r)
    n_m, n_p = int(mv.sum()), int(pv.sum())
    yp = yy[pv]
    pos, neg = int((yp == 1).sum()), int((yp == 0).sum())
    mp = rp = None
    if pos and neg:
        mp = _auc(m[pv], yp)
        rp = _auc(r[pv], yp)
    return {"model_auc_all": _auc(m[mv], yy[mv]) if n_m else None,
            "model_auc_paired": mp, "rule_auc_paired": rp,
            "auc_lift": (mp - rp) if (mp is not None and rp is not None) else None,
            "n_model": n_m, "n_paired": n_p,
            "rule_missing_rate": round(1 - n_p / n_m, 4) if n_m else None,
            "paired_pos": pos, "paired_neg": neg}


def _round_pairing(p):
    """顯示用：AUC 取 4 位，lift 用取位後的兩個數相減（畫面上的數字自洽）。"""
    if not p:
        return p
    q = dict(p)
    for k in ("model_auc_all", "model_auc_paired", "rule_auc_paired"):
        q[k] = round(q[k], 4) if q.get(k) is not None else None
    q["auc_lift"] = (round(q["model_auc_paired"] - q["rule_auc_paired"], 4)
                     if (q["model_auc_paired"] is not None and q["rule_auc_paired"] is not None) else None)
    return q


def _walkforward_eval(parsed, y, scores, rmult, k: int = 5, l2: float = 1.0, mode: str = "all",
                      exclude=None, fit_final: bool = True) -> dict:
    """★ F-06／Phase 2（2026-11-04）：共用的 expanding-window walk-forward 評估核心。
    把依時間排序的樣本切成 k+1 段，第 j 次用「前 j 段」訓練、對「第 j+1 段」預測（1≤j≤k）；
    每個 fold 的特徵選擇、中位數填補、標準化都只 fit 在該次訓練段，杜絕未來資料洩漏。
    mode 決定特徵組合（供多模型競賽用）：
      - "all"     ：規則分數 score ＋ 全部覆蓋率足夠的特徵
      - "features"：只用特徵、不含規則分數
      - "rule"    ：只用規則分數（＝規則基準當成一個模型）
    回傳 out-of-fold 指標與「用全資料擬合的最終模型」係數（供解釋與落地）。"""
    _excl = set(exclude or [])

    def _mode_keys(keys, use_score):
        keys = [kk for kk in keys if kk not in _excl]    # ★ ablation：去除指定因子（每個 fold 與最終模型一致）
        if mode == "rule":
            return [], True
        if mode == "features":
            return keys, False
        return keys, use_score

    n = len(parsed)
    kk = max(2, k)
    block = n // (kk + 1)
    oof = np.full(n, np.nan)
    if block >= 1:
        for j in range(1, kk + 1):
            tr_end = j * block
            va_end = (j + 1) * block if j < kk else n
            train = parsed[:tr_end]
            keys, use_score = _mode_keys(*_select_keys(train))   # 只在訓練段選特徵
            if not keys and not use_score:
                continue
            med, score_med = _fit_prep(train, keys, use_score)    # 只在訓練段算填補值
            Xtr, _ = _build_X(train, keys, use_score, med, score_med)
            Xva, _ = _build_X(parsed[tr_end:va_end], keys, use_score, med, score_med)
            Xtr_s, mean, std = _standardize(Xtr)                  # 只在訓練段算標準化參數
            w, b = _fit_logreg(Xtr_s, y[:tr_end], l2=l2)
            Xva_s, _, _ = _standardize(Xva, mean, std)            # 驗證段只套用
            oof[tr_end:va_end] = _sigmoid(Xva_s @ w + b)
    val = np.isfinite(oof)
    model_auc = _auc(oof[val], y[val]) if val.any() else None
    base_auc = _auc(scores[val], y[val]) if val.any() else None   # 基準：同一批驗證樣本、只用規則分數
    pairing = _paired_auc(oof[val], scores[val], y[val]) if val.any() else None   # ★ M03：交集上比
    brier = round(float(np.mean((oof[val] - y[val]) ** 2)), 4) if val.any() else None
    # ★ 2026-11-11（因子 ablation）：OOS「選中淨 R」＝模型在驗證段判為會贏（prob>0.5）的那些訊號，
    # 其實算淨 R 平均。這是審查 §三 3.3 要的「樣本外淨期望值」，供去一因子比較貢獻。
    sel = val & (oof > 0.5)
    oos_sel_n = int(sel.sum())
    oos_sel_net_r = round(float(rmult[sel].mean()), 3) if oos_sel_n >= 1 else None
    deciles = []
    vidx = np.where(val)[0]
    if len(vidx) >= 10:
        order = vidx[np.argsort(oof[vidx], kind="mergesort")]
        m = len(order)
        for g in range(10):
            gi = order[g * m // 10:(g + 1) * m // 10]
            if len(gi):
                deciles.append({"decile": g + 1, "n": int(len(gi)),
                                "win_rate": round(float(y[gi].mean()) * 100, 1),
                                "avg_prob": round(float(oof[gi].mean()) * 100, 1),     # 12/31：校準用（預測勝率）
                                "avg_r": round(float(rmult[gi].mean()), 3)})
    # ── 最終模型（全資料，同 mode）＋係數（標準化空間）；只要驗證數字時 fit_final=False 省一次擬合 ──
    keys_all, use_score_all = _mode_keys(*_select_keys(parsed)) if fit_final else ([], False)
    prep, Xs = _fit_transform(parsed, keys_all, use_score_all)     # ★ M02：最終模型的轉換一併保存
    cols = prep["cols"]
    if cols:
        mean, std = prep["mean"], prep["std"]
        w, b = _fit_logreg(Xs, y, l2=l2)
    else:
        mean = std = w = np.zeros(0); b = 0.0; prep = None
    pm = _prob_metrics(oof[val], y[val], scores[val]) if val.any() else {}
    return {"n_eval": int(val.sum()), "model_auc": model_auc, "base_auc": base_auc, "brier": brier,
            "log_loss": pm.get("log_loss"), "pr_auc": pm.get("pr_auc"), "base_pr_auc": pm.get("base_pr_auc"),
            "pr_auc_base_rate": pm.get("pr_auc_base_rate"),
            "pairing": pairing, "prep": prep,
            "oos_sel_net_r": oos_sel_net_r, "oos_sel_n": oos_sel_n,
            "deciles": deciles, "cols": cols, "mean": mean, "std": std, "w": w, "b": b}


def _dated_fold_split(tr_all, ek, eo, cut):
    """★ 2026-12-20 審查 M08：一折的訓練段切成 (有效訓練, purged, quarantined)，每折只建一次集合
    （原本逐列重建 set(tr_q)／set(tr_p)）。輸出順序與內容和舊寫法完全相同。"""
    q = {i for i in tr_all if not ek[i] or eo[i] is None}                        # 隔離：實現日不可靠
    tr_q = [i for i in tr_all if i in q]
    p = {i for i in tr_all if i not in q and (cut is None or eo[i] >= cut)}      # purge：標籤太晚成熟
    tr_p = [i for i in tr_all if i in p]
    tr = [i for i in tr_all if i not in q and i not in p]
    return tr, tr_p, tr_q


def _walkforward_eval_dated(parsed, y, scores, rmult, bar_dates, end_dates, end_known=None,
                            k: int = 5, l2: float = 1.0, mode: str = "all",
                            exclude=None, embargo_days: int = None, with_oof: bool = False) -> dict:
    """★ 2026-11-11 M01/M02 第一刀：日期感知的 purged expanding-window 驗證核心（研究對照用）。

    與既有 _walkforward_eval（按筆數 n//(k+1) 切、無 purge）**並列對照、不取代**——
    把日期感知版設為預設會改研究報表數字，需使用者核准後另行切換（見 DECISION_LOG）。

    規則（對應審查 M01/M02）：
      - 按「決策日」切 k+1 段：同一 bar_date 永不跨 train/val 邊界。
      - Purge：訓練樣本的標籤實現日 end_date 必須 < 該折驗證期第一個決策日 − embargo_days，
        否則自訓練段剔除（訓練標籤在驗證決策日後才成熟＝洩漏）。
      - M02 隔離：end_known=False（exit_date 缺、實現日不可靠）的樣本不進任何訓練段
        （quarantined），不以 bar_date fallback 冒充當日成熟；仍可作驗證樣本（其 y 為實際結果）。
      - protocol：逐折記錄 train/val 日期範圍、原始/有效訓練數、purged、quarantined——
        對應 M01「記錄每折刪除數、日期與有效樣本」與 evaluation_protocol 要求。
    """
    _excl = set(exclude or [])
    if embargo_days is None:
        embargo_days = EMBARGO_DAYS
    n = len(parsed)
    ek = list(end_known) if end_known is not None else [True] * n
    bo = [_date_ord(d) for d in bar_dates]
    eo = [_date_ord(d) for d in end_dates]

    def _mode_keys(sel):
        keys, use_score = _select_keys(sel)
        keys = [kk for kk in keys if kk not in _excl]
        if mode == "rule":
            return [], True
        if mode == "features":
            return keys, False
        return keys, use_score

    # 依決策日切 k+1 段（每段約 n/(k+1) 筆，但整日不拆）
    days = sorted({d for d in bar_dates if d})
    kk_ = max(2, k)
    if len(days) < kk_ + 1:
        return {"ok": False, "reason": "too_few_days", "n_days": len(days)}
    by_day = {}
    for i, d in enumerate(bar_dates):
        by_day.setdefault(d, []).append(i)
    target = n / (kk_ + 1)
    blocks, cur, cnt = [], [], 0
    for d in days:
        cur.append(d); cnt += len(by_day[d])
        if cnt >= target and len(blocks) < kk_:
            blocks.append(cur); cur, cnt = [], 0
    if cur:
        blocks.append(cur)
    if len(blocks) < kk_ + 1:
        return {"ok": False, "reason": "too_few_days", "n_days": len(days)}

    oof = np.full(n, np.nan)
    grad = None
    protocol = {"split": "by_decision_day", "embargo_days": embargo_days, "folds": [],
                "note": "train.label_available_at(end_date) < validation.first_decision_date − embargo；"
                        "end_date 缺（end_known=False）的樣本隔離出訓練段"}
    for j in range(1, len(blocks)):
        train_days = [d for b in blocks[:j] for d in b]
        val_days = blocks[j]
        cut = _date_ord(val_days[0])
        if cut is not None:
            cut -= embargo_days
        tr_all = [i for d in train_days for i in by_day[d]]
        tr, tr_p, tr_q = _dated_fold_split(tr_all, ek, eo, cut)
        va = [i for d in val_days for i in by_day[d]]
        protocol["folds"].append({"train_days": [train_days[0], train_days[-1]],
                                  "val_days": [val_days[0], val_days[-1]],
                                  "n_train_raw": len(tr_all), "n_train": len(tr),
                                  "n_purged": len(tr_p), "n_quarantined": len(tr_q), "n_val": len(va)})
        if not tr or not va:
            continue
        sel = [parsed[i] for i in tr]
        keys, use_score = _mode_keys(sel)
        if not keys and not use_score:
            continue
        med, score_med = _fit_prep(sel, keys, use_score)
        Xtr, _ = _build_X(sel, keys, use_score, med, score_med)
        Xva, _ = _build_X([parsed[i] for i in va], keys, use_score, med, score_med)
        Xtr_s, mean, std = _standardize(Xtr)
        w, b = _fit_logreg(Xtr_s, y[np.array(tr)], l2=l2)
        grad = max(grad or 0.0, _grad_max(Xtr_s, y[np.array(tr)], w, b, l2))
        Xva_s, _, _ = _standardize(Xva, mean, std)
        pv = _sigmoid(Xva_s @ w + b)
        for z, i in enumerate(va):
            oof[i] = pv[z]
    val = np.isfinite(oof)
    model_auc = _auc(oof[val], y[val]) if val.any() else None
    base_auc = _auc(scores[val], y[val]) if val.any() else None
    pairing = _paired_auc(oof[val], scores[val], y[val]) if val.any() else None   # ★ M03：交集上比
    brier = round(float(np.mean((oof[val] - y[val]) ** 2)), 4) if val.any() else None
    sel_m = val & (oof > 0.5)
    oos_sel_n = int(sel_m.sum())
    oos_sel_net_r = round(float(rmult[sel_m].mean()), 3) if oos_sel_n >= 1 else None
    # ★ 2026-11-12 M01 口徑切換（使用者核准）：dated 成為主口徑，補齊與 legacy 同格式的十分位
    deciles = []
    vidx = np.where(val)[0]
    if len(vidx) >= 10:
        order = vidx[np.argsort(oof[vidx], kind="mergesort")]
        m = len(order)
        for g in range(10):
            gi = order[g * m // 10:(g + 1) * m // 10]
            if len(gi):
                deciles.append({"decile": g + 1, "n": int(len(gi)),
                                "win_rate": round(float(y[gi].mean()) * 100, 1),
                                "avg_prob": round(float(oof[gi].mean()) * 100, 1),     # 12/31：校準用（預測勝率）
                                "avg_r": round(float(rmult[gi].mean()), 3)})
    return {"ok": True, "n_eval": int(val.sum()),
            "model_auc": round(model_auc, 4) if model_auc is not None else None,
            "base_auc": round(base_auc, 4) if base_auc is not None else None,
            "brier": brier, "oos_sel_net_r": oos_sel_net_r, "oos_sel_n": oos_sel_n,
            "deciles": deciles, "protocol": protocol, "pairing": pairing,
            "fit_grad_max": None if grad is None else float(f"{grad:.2g}"),
            **({"oof": oof} if with_oof else {}),
            **(_prob_metrics(oof[val], y[val], scores[val]) if val.any() else
               {"log_loss": None, "pr_auc": None, "base_pr_auc": None, "pr_auc_base_rate": None})}


ABLATION_MAX_FACTORS = 120      # 一次最多逐一移除這麼多個因子（每個因子要重訓 k 次）
_ABLATION_LOCK = threading.Lock()


def _derived_keys() -> list:
    """決策衍生欄（進場價、停損價、股數、成本…）：不是市場因子，見 learning._IC_DERIVED。"""
    import learning
    return sorted(learning._IC_DERIVED)


def _primary_eval(ds, k, l2, mode="all", exclude=None, with_oof=False) -> dict:
    """★ 2026-12-31 研究報表的主口徑：依決策日切分＋purge（_walkforward_eval_dated）。資料缺日期或交易日太少時
    退回按筆數切分並在 eval_method 標明，不假裝已切換。"""
    try:
        ev = _walkforward_eval_dated(ds["parsed"], ds["y"], ds["score"], ds["rmult"], ds.get("bar_dates") or [],
                                     ds.get("end_dates") or [], ds.get("end_known"), k=k, l2=l2, mode=mode,
                                     exclude=exclude, with_oof=with_oof)
    except Exception as e:
        ev = {"ok": False, "reason": str(e)[:200]}
    if ev.get("ok"):
        return dict(ev, eval_method="dated_purged_walkforward")
    leg = _legacy_eval(ds, k, l2, mode, exclude)
    return dict(leg, eval_method="time_series_walkforward", fallback_reason=ev.get("reason"))


def _legacy_eval(ds, k, l2, mode="all", exclude=None) -> dict:
    return _walkforward_eval(ds["parsed"], ds["y"], ds["score"], ds["rmult"], k=k, l2=l2, mode=mode, exclude=exclude,
                             fit_final=False)


def factor_ablation(direction: str = "buy", k: int = 5, l2: float = 1.0) -> dict:
    """因子 ablation（§三 3.3）：逐一拿掉單一因子重訓，看「樣本外淨期望值」有沒有變差。
    delta_net_r = 全特徵 OOS 選中淨 R − 去除該因子後 OOS 選中淨 R：
      >0 ＝ 該因子對樣本外淨期望 R 有正貢獻（值得保留/接入）；
      <0 ＝ 拿掉反而更好（可能只是雜訊或與他因子重複計分）。
    ★ 2026-12-31：改用日期感知＋purge 的切分（與 train_and_eval 同一主口徑）；原本按筆數切分，同一天會同時落在
    訓練與驗證，訓練標籤也可能在驗證期才實現。舊口徑的整體基準留在 legacy_count_based 對照。
    純研究；多空分開、不接正式訊號。一次重訓要數十秒，網頁端點走背景計算，同時只跑一份。"""
    with _ABLATION_LOCK:
        return _factor_ablation(direction, k, l2)


def _factor_ablation(direction, k, l2):
    ds = build_dataset(direction)
    if not ds.get("ok"):
        return {"ok": False, "reason": ds.get("reason", "insufficient"),
                "n": ds.get("n", 0), "min_samples": MIN_SAMPLES, "direction": direction}
    keys, _use = _select_keys(ds["parsed"])      # 覆蓋率足夠的候選因子（不含 score；score 以 base_auc 另行比較）
    full = _primary_eval(ds, k, l2)
    method = full["eval_method"]
    base_net = full.get("oos_sel_net_r")
    base_auc = full.get("model_auc")
    derived = set(_derived_keys())
    run = (lambda kk: _primary_eval(ds, k, l2, exclude=[kk])) if method.startswith("dated") else \
          (lambda kk: _legacy_eval(ds, k, l2, exclude=[kk]))
    factors = []
    for kk in keys[:ABLATION_MAX_FACTORS]:
        drop = run(kk)
        d_net = (None if base_net is None or drop.get("oos_sel_net_r") is None
                 else round(base_net - drop["oos_sel_net_r"], 3))
        d_auc = (None if base_auc is None or drop.get("model_auc") is None
                 else round(base_auc - drop["model_auc"], 3))
        factors.append({"factor": kk, "delta_net_r": d_net, "delta_auc": d_auc, "derived": kk in derived,
                        "drop_net_r": drop.get("oos_sel_net_r"), "drop_auc": drop.get("model_auc"),
                        "drop_sel_n": drop.get("oos_sel_n")})
    factors.sort(key=lambda z: (z["delta_net_r"] is None, -(z["delta_net_r"] or 0.0)))
    out = {"ok": True, "direction": direction, "n": ds["n"], "n_eval": full.get("n_eval"), "eval_method": method,
           "protocol": full.get("protocol"), "n_factors_skipped": max(0, len(keys) - ABLATION_MAX_FACTORS),
           "baseline": {"oos_sel_net_r": base_net, "oos_sel_n": full.get("oos_sel_n"),
                        "model_auc": base_auc, "rule_auc": full.get("base_auc")},
           "factors": factors, "k": k, "l2": l2,
           "metric": "leave-one-factor-out：全特徵 OOS 選中淨 R − 去除該因子後 OOS 選中淨 R（prob>0.5 選中樣本的平均實算淨 R）",
           "disclaimer": "walk-forward（擴張視窗、per-fold fit）去一因子重訓。delta_net_r>0＝該因子對樣本外"
                         "淨期望 R 有正貢獻，<0＝拿掉反而更好（可能雜訊/重複計分）。沒有做顯著性檢定，樣本期間短、單一 fold "
                         "噪音大，delta 僅供觀察、非保證；多空分開、不接正式訊號。"}
    if method.startswith("dated"):
        lg = _legacy_eval(ds, k, l2)
        out["legacy_count_based"] = {"oos_sel_net_r": lg.get("oos_sel_net_r"), "oos_sel_n": lg.get("oos_sel_n"),
                                     "model_auc": lg.get("model_auc"), "n_eval": lg.get("n_eval"),
                                     "note": "2026-12-31 前的主口徑（按筆數切分、無 purge），只供對照"}
    else:
        out["fallback_reason"] = full.get("fallback_reason")
    return out


def feature_drift(ds, top: int = 10) -> dict:
    """★ 2026-12-31 特徵漂移（PSI）：前三分之二訊號日 對 後三分之一，依前段十分位切箱。經驗上 >0.25 視為明顯變動。只報告。"""
    bd = ds.get("bar_dates") or []
    days = sorted({d for d in bd if d})
    if len(days) < 6:
        return {"ok": False, "reason": "too_few_days"}
    cut = days[len(days) * 2 // 3]
    keys, _ = _select_keys(ds["parsed"])
    rows = []
    for k in keys:
        a = np.array([f[k] for (f, _s), d in zip(ds["parsed"], bd) if k in f and d and d < cut], dtype=float)
        b = np.array([f[k] for (f, _s), d in zip(ds["parsed"], bd) if k in f and d and d >= cut], dtype=float)
        if len(a) < 100 or len(b) < 100:
            continue
        edges = np.unique(np.quantile(a, np.linspace(0, 1, 11)[1:-1]))
        nb = len(edges) + 1
        pa = np.bincount(np.searchsorted(edges, a, side="right"), minlength=nb) / len(a)
        pb = np.bincount(np.searchsorted(edges, b, side="right"), minlength=nb) / len(b)
        pa, pb = np.clip(pa, 1e-3, None), np.clip(pb, 1e-3, None)
        rows.append({"feature": k, "psi": round(float(((pb - pa) * np.log(pb / pa)).sum()), 3)})
    rows.sort(key=lambda r: -r["psi"])
    return {"ok": True, "split_day": cut, "n_features": len(rows), "n_over_025": sum(r["psi"] > 0.25 for r in rows),
            "top": rows[:top]}


def train_and_eval(k: int = 5, l2: float = 1.0, persist: bool = True, target: str = "research") -> dict:
    """訓練＋時間序列 walk-forward 交叉驗證＋和規則分數基準比較；可選擇把最終模型存進 meta。
    最終落地模型用全部資料擬合（供日後 shadow 評分）；persist 時另把本次版本追加進版本歷史。
    ★ 2026-11-12（S-P0-06）：target="research"（預設，行為不變）＝Research 單次出場標籤；
    target="champion"＝Champion 分批淨 R 標籤、僅已定案樣本，只評估、不落地（persist 強制關閉），
    不覆寫現有 shadow 模型。research 結果另附 champion_target 對照摘要。"""
    if target != "research":
        persist = False
    ds = build_dataset(target=target)
    if not ds.get("ok"):
        return {"ok": False, "reason": ds.get("reason", "insufficient"), "n": ds.get("n", 0),
                "min_samples": MIN_SAMPLES, "target": target, "label_definition": TARGETS.get(target)}
    parsed = ds["parsed"]; y = ds["y"]; scores = ds["score"]; rmult = ds["rmult"]
    n = len(parsed)
    ev = _walkforward_eval(parsed, y, scores, rmult, k=k, l2=l2, mode="all")
    cols, w = ev["cols"], ev["w"]
    coef = sorted([{"feature": cols[i], "weight": round(float(w[i]), 4)} for i in range(len(cols))],
                  key=lambda z: -abs(z["weight"]))
    # ★ 2026-11-12 M01/M02 口徑切換（使用者核准「一和二可以做」）：主口徑＝日期感知 purged
    # walk-forward（_walkforward_eval_dated：按決策日切分、標籤成熟 purge、缺實現日隔離）。
    # 按筆數切分版（審查 M01 指出的洩漏口徑）降為 legacy_count_based 對照、不再是主數字。
    # dated 不可用（資料缺 bar_date／交易日太少）時誠實退回 legacy 並明標，不假裝已切換。
    # 持久化模型不變：最終權重本就是全資料擬合（與切折方式無關），僅評估數字換口徑。
    try:
        evd = _walkforward_eval_dated(parsed, y, scores, rmult,
                                      ds.get("bar_dates") or [], ds.get("end_dates") or [],
                                      ds.get("end_known"), k=k, l2=l2, mode="all")
    except Exception as _e:
        evd = {"ok": False, "error": str(_e)}
    dated_ok = bool(isinstance(evd, dict) and evd.get("ok"))
    pri = evd if dated_ok else ev
    ma, ba = pri["model_auc"], pri["base_auc"]
    out = {"ok": True, "n": n, "direction": ds.get("direction", "buy"),
           "n_eval": pri["n_eval"],
           "eval_method": "dated_purged_walkforward" if dated_ok else "time_series_walkforward",
           "win_base_rate": round(float(y.mean()) * 100, 1),
           "model_auc": round(ma, 4) if ma is not None else None,
           "baseline_auc_rule_score": round(ba, 4) if ba is not None else None,
           "auc_lift": (_round_pairing(pri.get("pairing")) or {}).get("auc_lift"),   # ★ M03：交集上的差
           "auc_pairing": _round_pairing(pri.get("pairing")),
           "brier": pri["brier"],
           # ★ 2026-12-21：只報告，不進晉升閘門（PR-AUC 的隨機基準＝pr_auc_base_rate＝驗證段正例比例）
           "log_loss": pri.get("log_loss"), "pr_auc": pri.get("pr_auc"), "base_pr_auc": pri.get("base_pr_auc"),
           "pr_auc_base_rate": pri.get("pr_auc_base_rate"),
           "deciles": pri["deciles"], "top_features": coef[:15],
           "n_features": len(cols), "trained_at": _now_tw()}
    out["target"] = target
    out["label_definition"] = TARGETS[target]
    out["dated"] = evd
    out["fillable"] = _eval_fillable(ds, k, l2)
    try:
        out["feature_drift"] = feature_drift(ds)
    except Exception as _e:
        out["feature_drift"] = {"ok": False, "reason": str(_e)[:200]}
    if target == "research":
        # Champion 目標對照：同一套評估協定、換成正式出場規則的標籤。樣本不足就誠實回 insufficient。
        try:
            c = train_and_eval(k=k, l2=l2, persist=False, target="champion")
            out["champion_target"] = {kk: c.get(kk) for kk in (
                "ok", "reason", "n", "min_samples", "n_eval", "eval_method", "win_base_rate", "model_auc",
                "baseline_auc_rule_score", "auc_lift", "brier", "log_loss", "pr_auc", "pr_auc_base_rate",
                "label_definition", "fillable")}
        except Exception as _e:
            out["champion_target"] = {"ok": False, "reason": "error", "error": str(_e)}
    if dated_ok:
        lma, lba = ev["model_auc"], ev["base_auc"]
        out["legacy_count_based"] = {
            "n_eval": ev["n_eval"],
            "model_auc": round(lma, 4) if lma is not None else None,
            "base_auc": round(lba, 4) if lba is not None else None,
            "brier": ev["brier"], "log_loss": ev.get("log_loss"), "pr_auc": ev.get("pr_auc"),
            "note": "按筆數 n//(k+1) 切分、無 purge（審查 M01 指出的洩漏口徑）——僅供對照，"
                    "與主數字差距大代表原評估受標籤成熟洩漏影響。"}
        out["dated_note"] = ("主口徑＝dated（按決策日切分＋purge：訓練標籤實現日須早於驗證首日"
                             "−embargo＋缺實現日隔離；2026-11-12 使用者核准切換）；"
                             "legacy_count_based 為舊按筆數口徑對照。")
    else:
        out["dated_note"] = ("dated 口徑不可用（" + str(evd.get("reason") or evd.get("error") or "原因不明")
                             + "），本次主數字退回按筆數 walk-forward（尚未切換）。")
    # ★ 2026-12-05 稽核 F-07：已有站主採用的 champion 時，手動「訓練」不得覆寫它的權重（META_KEY 是
    # shadow 平行評分用的模型；原本按一次訓練就被預設設定蓋掉，champion 中繼資料卻還寫著舊設定）。
    # 要換模型請走挑戰者評估＋晉升流程。champion 狀態讀不到時同樣不寫（fail-closed）。
    if persist:
        try:
            from state_store import store
            cst, cval = store.read_meta(CHAMPION_KEY)
            if cst == "ok" and cval:
                out["persisted"] = False
                out["persist_skipped"] = "已有採用中的 champion，訓練結果只供參考、不覆寫；要更換請走挑戰者評估與晉升"
            elif cst == "error":
                out["persisted"] = False
                out["persist_skipped"] = "無法讀取 champion 狀態，為避免覆寫本次不寫入"
            else:
                _ex = dict(trained_at=out["trained_at"], n=n, model_auc=out["model_auc"],
                           baseline_auc=out["baseline_auc_rule_score"], source="training",
                           config_id=_config_for("all", l2))
                payload = (_model_payload(ev["prep"], w, ev["b"], **_ex) if ev.get("prep") else
                           {"keys": cols, "mean": ev["mean"].tolist(), "std": ev["std"].tolist(),
                            "w": w.tolist(), "b": float(ev["b"]), **_ex})
                payload["version_id"] = "mv_" + _canon_hash(payload)
                wr = getattr(store, "write_metas_atomic", None)
                if callable(wr):     # ★ M06：寫入當下（同一交易）再確認沒有已採用的 champion，有就不覆寫
                    r = wr({META_KEY: payload}, {CHAMPION_KEY: None})
                    ok = r == "ok"
                    if r == "conflict":
                        out["persist_skipped"] = "寫入當下發現已有採用中的 champion，訓練結果只供參考、不覆寫"
                else:
                    ok = store.set_meta(META_KEY, payload)
                out["persisted"] = bool(ok)
                if ok:
                    _save_version_safe(out)      # Phase 2：追加版本歷史（失敗不影響訓練本身）
                elif not out.get("persist_skipped"):
                    out["persist_error"] = "寫入失敗"
        except Exception as e:
            out["persisted"] = False; out["persist_error"] = str(e)
    return out


def load_champion() -> Optional[dict]:
    """載入目前 champion 模型（META_KEY）。供 shadow 平行評分一次載入、批次使用。無模型回 None。"""
    try:
        from state_store import store
        m = store.get_meta(META_KEY)
        if not m or not m.get("keys"):
            return None
        return m
    except Exception as e:
        logger.warning(f"load_champion: {e}")
        return None


def prob_with_model(m: Optional[dict], feat: dict, score: Optional[float] = None) -> Optional[float]:
    """用「已載入」的模型 dict 對一筆特徵算勝率（0~1）。無模型回 None。"""
    try:
        if not m or not m.get("keys"):
            return None
        w, b = np.array(m["w"], dtype=float), float(m["b"])
        _x, z, _tv, _legacy = _vectorize(m, feat, score)     # ★ M02：與驗證同一轉換（legacy 模型照舊）
        return float(_sigmoid(float(z @ w) + b))
    except Exception as e:
        logger.warning(f"prob_with_model: {e}")
        return None


def score_features(feat: dict, score: Optional[float] = None) -> Optional[float]:
    """用已存的 champion 模型對一筆特徵算勝率（0~1）。無模型回 None。
    注意：此函式不影響即時訊號的產生；僅供 shadow 平行記錄 model_prob 與解釋用。"""
    return prob_with_model(load_champion(), feat, score)


# ═══════════════════════ Phase 2：量化研究升級（2026-11-04） ═══════════════════════
# 全部屬「離線評估／比較／記錄」，不改動即時訊號、不自動把任何模型晉升為正式champion
# （維持使用者「用 c」暫停自動進化的決定）。晉升與否仍由使用者手動決定。

# 多模型競賽的參賽設定：同一批資料、同一套時序 walk-forward，只改特徵組合與正則強度。
_COMPETITION_CONFIGS = [
    {"id": "rule_only",      "label": "純規則分數（基準）",      "mode": "rule",     "l2": 1.0},
    {"id": "features_only",  "label": "只用特徵（不含規則分數）", "mode": "features", "l2": 1.0},
    {"id": "rule_feats_l2_1", "label": "規則＋特徵（標準正則）",  "mode": "all",      "l2": 1.0},
    {"id": "rule_feats_l2_03", "label": "規則＋特徵（較弱正則）", "mode": "all",      "l2": 0.3},
    {"id": "rule_feats_l2_3", "label": "規則＋特徵（較強正則）",  "mode": "all",      "l2": 3.0},
]


# ★ 2026-12-31 只在競賽報告並列、不參加排名也不進挑戰者／晉升（_COMPETITION_CONFIGS 不變，設定編號不變）：
#   · l2 在損失函數裡會再除以筆數，0.3／1／3 對幾千筆資料幾乎一樣，另跑真的有差別的強度；
#   · 排除決策衍生欄（進場價、股數、成本），看模型是不是只靠價位高低。
_EXTRA_CONFIGS = [
    {"id": "rule_feats_l2_100", "label": "規則＋特徵（正則 100）", "mode": "all", "l2": 100.0},
    {"id": "rule_feats_l2_1000", "label": "規則＋特徵（正則 1000）", "mode": "all", "l2": 1000.0},
    {"id": "rule_feats_no_derived", "label": "規則＋特徵（排除決策衍生欄）", "mode": "all", "l2": 1.0, "no_derived": True},
]
SAME_CORR = 0.999


def run_competition(k: int = 5) -> dict:
    """多模型競賽：用同一批已結算 shadow 資料與同一套時序 walk-forward，評估多種特徵組合／
    正則強度，產出排行榜（依 out-of-fold AUC 由高到低，平手比 Brier 低者）。只評估比較、
    不改 champion、不自動晉升。
    ★ 2026-12-31：排名改用日期感知＋purge 的切分（與 train_and_eval 同一主口徑），舊數字留在各列 legacy_count_based；
    另附等效設定、收斂檢查與過度配適機率（PBO），都只報告。"""
    ds = build_dataset()
    if not ds.get("ok"):
        return {"ok": False, "reason": ds.get("reason", "insufficient"), "n": ds.get("n", 0),
                "min_samples": MIN_SAMPLES}
    y = ds["y"]
    base_auc, n_eval, method, why, oofs = None, 0, None, None, {}

    def _entry(cfg):
        nonlocal base_auc, n_eval, method, why
        exc = _derived_keys() if cfg.get("no_derived") else None
        ev = _primary_eval(ds, k, cfg["l2"], cfg["mode"], exclude=exc, with_oof=True)
        if method is None:
            method, why = ev["eval_method"], ev.get("fallback_reason")
            base_auc, n_eval = ev["base_auc"], ev["n_eval"]     # 同一批驗證樣本的規則基準，各參賽者一致
        if ev.get("oof") is not None:
            oofs[cfg["id"]] = ev["oof"]
        ma, gm = ev["model_auc"], ev.get("fit_grad_max")
        keys, us = _select_keys(ds["parsed"])
        keys, us = _apply_mode([x for x in keys if x not in set(exc or ())], us, cfg["mode"])
        e = {"id": cfg["id"], "label": cfg["label"], "mode": cfg["mode"], "l2": cfg["l2"],
             "model_auc": round(ma, 4) if ma is not None else None,
             "brier": ev["brier"], "n_features": len(keys) + (1 if us else 0),
             "auc_lift": (_round_pairing(ev.get("pairing")) or {}).get("auc_lift"),   # ★ M03：各自交集
             "auc_pairing": _round_pairing(ev.get("pairing")),
             "fit_grad_max": gm, "converged": None if gm is None else gm <= CONVERGED_GRAD,
             "eval_method": ev["eval_method"], "fallback_reason": ev.get("fallback_reason")}
        if ev["eval_method"].startswith("dated"):
            lg = _legacy_eval(ds, k, cfg["l2"], cfg["mode"], exc)
            e["legacy_count_based"] = {"model_auc": round(lg["model_auc"], 4) if lg["model_auc"] is not None else None,
                                       "brier": lg["brier"], "n_eval": lg["n_eval"]}
        return e

    entries = [_entry(c) for c in _COMPETITION_CONFIGS]
    entries.sort(key=lambda e: (-(e["model_auc"] if e["model_auc"] is not None else -1),
                                e["brier"] if e["brier"] is not None else 1.0))
    # 1/2：只有通過日期切分驗證的才給名次。退回按筆數切分的可能用到當時還不知道的結果，數字照列、只供參考
    entries.sort(key=lambda e: not e["eval_method"].startswith("dated"))
    ranked = sum(e["eval_method"].startswith("dated") for e in entries)
    for i, e in enumerate(entries):
        e["rank"] = i + 1 if i < ranked else None
    extra = [_entry(c) for c in _EXTRA_CONFIGS]
    return {"ok": True, "n": ds["n"], "n_eval": n_eval, "eval_method": method, "fallback_reason": why,
            "win_base_rate": round(float(y.mean()) * 100, 1),
            "baseline_auc_rule_score": round(base_auc, 4) if base_auc is not None else None,
            "entries": entries, "extra_entries": extra, "equivalent_configs": _equivalent(oofs),
            "pbo": _competition_pbo(ds, {c["id"]: oofs[c["id"]] for c in _COMPETITION_CONFIGS if c["id"] in oofs}),
            "evaluated_at": _now_tw()}


def _equivalent(oofs) -> list:
    """預測幾乎一樣（驗證段預測值相關 > SAME_CORR）的設定歸成一組：名義上不同、實際上是同一個模型。"""
    left, out = list(oofs), []
    while left:
        a = left.pop(0)
        grp = [a]
        for b in left[:]:
            m = np.isfinite(oofs[a]) & np.isfinite(oofs[b])
            x, z = oofs[a][m], oofs[b][m]
            if len(x) > 2 and x.std() > 0 and z.std() > 0 and np.corrcoef(x, z)[0, 1] > SAME_CORR:
                grp.append(b); left.remove(b)
        if len(grp) > 1:
            out.append(grp)
    return out


def _competition_pbo(ds, oofs) -> dict:
    """PBO（research/validation.pbo_cscv）：每個設定取「預測勝率前三分之一」的樣本，每個訊號日平均淨 R，當天沒選到記 0。"""
    from research.validation import pbo_cscv
    bd = ds.get("bar_dates") or []
    if len(oofs) < 2 or not bd:
        return {"pbo": None, "reason": "no_dated_oof"}
    val = np.all([np.isfinite(o) for o in oofs.values()], axis=0)
    idx = [i for i in range(len(bd)) if val[i] and bd[i]]
    days = sorted({bd[i] for i in idx})
    mat = {}
    for name, o in oofs.items():
        cut = float(np.quantile(o[idx], 2 / 3)) if idx else 0.0
        by = {d: [] for d in days}
        for i in idx:
            if o[i] >= cut:
                by[bd[i]].append(float(ds["rmult"][i]))
        mat[name] = [sum(v) / len(v) if v else 0.0 for v in by.values()]
    if len(days) < 20:
        return {"pbo": None, "reason": "too_few_days", "n_days": len(days)}
    r = pbo_cscv(mat, n_blocks=10)
    return {"pbo": None if r["pbo"] is None else round(r["pbo"], 3), "n_splits": r["n_splits"], "n_days": len(days),
            "note": "約 0.5 代表挑出來的第一名和隨便挑差不多；相鄰訊號日持有期重疊，數字偏樂觀，只供參考。"}


# 模型版本管理：每次正式訓練（persist）就把該版本的評估摘要追加進歷史，供排行榜與回溯。
HISTORY_KEY = "learning_models_history"
MAX_HISTORY = 50


def _save_version_safe(result: dict):
    """把一次訓練結果的摘要追加進版本歷史；任何失敗都只記 log，不影響訓練本身。"""
    try:
        from state_store import store
        st, hist = store.read_meta(HISTORY_KEY)
        hist = hist if (st == "ok" and isinstance(hist, list)) else []
        rec = {"version": max([int(h.get("version") or 0) for h in hist if isinstance(h, dict)] or [0]) + 1, "trained_at": result.get("trained_at"),
               "n": result.get("n"), "n_eval": result.get("n_eval"),
               "model_auc": result.get("model_auc"),
               "baseline_auc": result.get("baseline_auc_rule_score"),
               "auc_lift": result.get("auc_lift"), "brier": result.get("brier"),
               "n_features": result.get("n_features"), "eval_method": result.get("eval_method"),
               "top_features": (result.get("top_features") or [])[:5]}
        hist.append(rec)
        store.set_meta(HISTORY_KEY, hist[-MAX_HISTORY:])
    except Exception as e:
        logger.warning(f"_save_version_safe: {e}")


def list_model_versions() -> dict:
    """回傳已訓練模型的版本歷史與排行榜（依 out-of-fold AUC 由高到低）。"""
    try:
        from state_store import store
        st, hist = store.read_meta(HISTORY_KEY)
        if st == "error":
            return {"ok": False, "reason": "risk_state_unavailable", "versions": [], "leaderboard": []}
        hist = hist if (st == "ok" and isinstance(hist, list)) else []
    except Exception as e:
        logger.warning(f"list_model_versions: {e}")
        hist = []
    leaderboard = sorted([h for h in hist if h.get("model_auc") is not None],
                         key=lambda h: -h["model_auc"])
    return {"ok": True, "count": len(hist), "versions": hist, "leaderboard": leaderboard}


def explain_signal(feat: dict, score: Optional[float] = None) -> Optional[dict]:
    """AI 決策解釋：用現行 champion 模型解釋單筆訊號——回傳預測勝率、截距、以及各特徵在
    標準化空間的貢獻（weight × z），依絕對值排序。正貢獻＝推升勝率、負貢獻＝拉低。無模型回 None。"""
    try:
        from state_store import store
        m = store.get_meta(META_KEY)
        if not m or not m.get("keys"):
            return None
        keys = m["keys"]
        w, b = np.array(m["w"], dtype=float), float(m["b"])
        x, z, tv, legacy = _vectorize(m, feat, score)        # ★ M02：與驗證、評分同一轉換
        contrib = w * z
        prob = float(_sigmoid(float(z @ w) + b))
        items = sorted([{"feature": keys[i], "value": round(float(x[i]), 4),
                         "contribution": round(float(contrib[i]), 4)} for i in range(len(keys))],
                       key=lambda d: -abs(d["contribution"]))
        return {"prob": round(prob, 4), "bias": round(b, 4), "n_features": len(keys),
                "trained_at": m.get("trained_at"), "contributions": items,
                "transform_version": tv, "legacy": legacy,
                "transform_note": ("舊版權重沒有保存補值資訊，缺值以訓練平均代入（與當時驗證的中位數補值不同）；"
                                   "不以今天的資料重建當時的中位數" if legacy else None)}
    except Exception as e:
        logger.warning(f"explain_signal: {e}")
        return None


def explain_latest() -> dict:
    """解釋最近一筆 shadow 訊號（champion 模型）。供儀表板一眼看「模型為何這樣評分」。"""
    try:
        from state_store import store
        import shadow
        shadow.ensure_table()
        with store._conn() as conn:
            row = conn.execute(
                "SELECT code, name, direction, score, features, bar_date FROM shadow_signals "
                "ORDER BY created_at DESC LIMIT 1").fetchone()
        if not row:
            return {"ok": False, "reason": "no_signal"}
        row = dict(row)
        try:
            feats = json.loads(row.get("features") or "{}")
        except Exception:
            feats = {}
        ex = explain_signal(feats if isinstance(feats, dict) else {}, score=row.get("score"))
        if ex is None:
            return {"ok": False, "reason": "no_model"}
        ex.update({"ok": True, "code": row.get("code"), "name": row.get("name"),
                   "direction": row.get("direction"), "bar_date": row.get("bar_date"),
                   "rule_score": row.get("score")})
        return ex
    except Exception as e:
        logger.warning(f"explain_latest: {e}")
        return {"ok": False, "reason": "error"}


# ═══════════════ B：半自動挑戰者框架（2026-11-04，使用者選定方案 B） ═══════════════
# 設計原則：
# - 更嚴謹的驗證：Purged（清掉與驗證期重疊持有的樣本）＋ Embargo（隔離帶）walk-forward，
#   外加「獨立 holdout」（最近一段完全不參與訓練/挑選）做最終檢驗——因為每筆標籤要持有數日，
#   不做 purge 會讓重疊持有期洩漏，plain walk-forward 仍可能偏樂觀。
# - 資料關卡：holdout 樣本數／獨立交易日數不足時直接標「資料不足、不建議晉升」，框架拒絕推薦。
# - 手動晉升：挑戰者只有通過關卡、在 holdout 勝過現任 champion 與規則基準，且站主按下採用才上位。
# - champion 僅供 shadow 平行記錄（model_prob）與解釋，絕不影響即時訊號的產生。
CHAMPION_KEY = "learning_champion"
HOLDOUT_FRAC = 0.2
EMBARGO_DAYS = 3
MIN_HOLDOUT = 100
MIN_HOLDOUT_DAYS = 8
PROMOTE_MARGIN = 0.01      # holdout AUC 至少要贏現任/基準這麼多才建議晉升


def _apply_mode(keys, use_score, mode):
    if mode == "rule":
        return [], True
    if mode == "features":
        return keys, False
    return keys, use_score


def _date_ord(s):
    try:
        import datetime as _dt
        return _dt.date.fromisoformat((s or "")[:10]).toordinal()
    except Exception:
        return None


def _eval_config(ds, dev_n, k, l2, mode, embargo):
    """對單一設定做 Purged+Embargo walk-forward（dev 段）＋ 獨立 holdout 檢驗。
    回傳 dev_auc（開發段 out-of-fold）與 holdout_auc/holdout_brier（最終獨立檢驗）。"""
    parsed, y, scores = ds["parsed"], ds["y"], ds["score"]
    bar_ords = [_date_ord(d) for d in ds["bar_dates"]]
    end_ords = [_date_ord(d) for d in ds["end_dates"]]
    n = len(parsed)

    def _fit_eval(tr_idx, te_idx):
        if not tr_idx or not te_idx:
            return None, []
        train = [parsed[i] for i in tr_idx]
        keys, use_score = _apply_mode(*_select_keys(train), mode)
        if not keys and not use_score:
            return None, []
        med, score_med = _fit_prep(train, keys, use_score)
        Xtr, cols = _build_X(train, keys, use_score, med, score_med)
        Xte, _ = _build_X([parsed[i] for i in te_idx], keys, use_score, med, score_med)
        Xtr_s, mean, std = _standardize(Xtr)
        w, b = _fit_logreg(Xtr_s, np.array([y[i] for i in tr_idx]), l2=l2)
        Xte_s, _, _ = _standardize(Xte, mean, std)
        return _sigmoid(Xte_s @ w + b), cols

    # ── dev 段：Purged + Embargo expanding walk-forward ──
    dev_oof = np.full(dev_n, np.nan)
    kk = max(2, k); block = dev_n // (kk + 1)
    if block >= 1:
        for j in range(1, kk + 1):
            tr_end = j * block
            va_end = (j + 1) * block if j < kk else dev_n
            val_ords = [bar_ords[i] for i in range(tr_end, va_end) if bar_ords[i] is not None]
            cut = (min(val_ords) - embargo) if val_ords else None     # 隔離帶：出場日 < 驗證起日−embargo 才可當訓練
            tr_idx = [i for i in range(0, tr_end)
                      if cut is None or end_ords[i] is None or end_ords[i] < cut]
            p, _ = _fit_eval(tr_idx, list(range(tr_end, va_end)))
            if p is not None:
                dev_oof[tr_end:va_end] = p
    dv = np.isfinite(dev_oof)
    dev_auc = _auc(dev_oof[dv], y[:dev_n][dv]) if dv.any() else None

    # ── 獨立 holdout：用 dev 段（對 holdout 做 purge）訓練最終模型、評在 holdout ──
    hold_idx = list(range(dev_n, n))
    hold_auc = hold_brier = None; n_features = 0
    if hold_idx:
        hold_ords = [bar_ords[i] for i in hold_idx if bar_ords[i] is not None]
        hcut = (min(hold_ords) - embargo) if hold_ords else None
        dev_idx = [i for i in range(0, dev_n)
                   if hcut is None or end_ords[i] is None or end_ords[i] < hcut]
        ph, cols = _fit_eval(dev_idx, hold_idx)
        if ph is not None:
            yh = y[hold_idx]
            hold_auc = _auc(ph, yh)
            hold_brier = round(float(np.mean((ph - yh) ** 2)), 4)
            n_features = len(cols)
    return {"dev_auc": dev_auc, "holdout_auc": hold_auc, "holdout_brier": hold_brier, "n_features": n_features}


_M03_ATTEMPTS_KEY = "learning_m03_attempts"


def _report_only(fn, *a) -> dict:
    """附加報告算不出來時記原因，不可影響既有的評估與建議。"""
    try:
        return fn(*a)
    except Exception as e:
        logger.warning(f"{fn.__name__}: {e}")
        return {"ok": False, "reason": str(e)[:200]}


def _pending_by_day(ds):
    """{訊號日: 還沒結案的候選筆數}（同方向）。讀不到回 None，不當成 0。"""
    if ds.get("pending_by_day") is not None:
        return ds["pending_by_day"]
    try:
        import shadow
        out = {}
        for r in shadow.iter_rows("id, bar_date", "kind='candidate' AND status='pending' AND direction=?",
                                  (ds.get("direction") or "buy",)):
            d = (r.get("bar_date") or "")[:10]
            out[d] = out.get(d, 0) + 1
        return out
    except Exception as e:
        logger.warning(f"_pending_by_day: {e}")
        return None


def _sealed_maturity(ds, hold_idx, preds) -> dict:
    """★ 2026-12-31 封存段最近幾天多半還有沒結案的單，而停損通常先結案，只看已結案會偏向虧損。
    揭露未結案比例，並用「當天全部結案」的訊號日另算一次 AUC。只報告，不進晉升條件。"""
    pend = _pending_by_day(ds)
    if pend is None:
        return {"ok": False, "reason": "pending_unavailable"}
    bd, y = ds["bar_dates"], ds["y"]
    first = min(bd[i] for i in hold_idx)
    np_ = sum(v for d, v in pend.items() if d >= first)
    keep = np.array([not pend.get(bd[i]) for i in hold_idx])
    yh = y[np.array(hold_idx)]
    auc = {}
    for name, p in preds.items():
        a = _auc(p[keep], yh[keep]) if keep.any() else None
        auc[name] = round(a, 4) if a is not None else None
    return {"ok": True, "pending": np_, "pending_share": round(np_ / (np_ + len(hold_idx)), 3),
            "n_mature": int(keep.sum()), "mature_days": len({bd[i] for i, kp in zip(hold_idx, keep) if kp}),
            "auc_mature": auc, "used_in_gate": False}


def _sealed_auc_diff(ds, hold_idx, preds) -> dict:
    """★ 2026-12-31 封存段 AUC 差（選中 − 規則基準、選中 − 現任）的 95% 區間：以訊號日區塊重抽，兩邊用同一批日子。
    同日站主核准 B4（OWNER-1231-QUANT7）：晉升除了原本的固定差距，還要這裡的區間下緣 > 0（見 _ci_gate）。"""
    import quant_stats as qs
    bd, ed, ek = ds["bar_dates"], ds["end_dates"], ds.get("end_known") or [True] * len(ds["bar_dates"])
    days = sorted({bd[i] for i in hold_idx})
    where = {d: [] for d in days}
    for pos, i in enumerate(hold_idx):
        where[bd[i]].append(pos)
    where = [np.array(where[d]) for d in days]
    yh = ds["y"][np.array(hold_idx)]
    L = qs.overlap_days(days, [qs.hold_trading_days(bd[i], ed[i]) for i in hold_idx if ek[i]])
    out = {"overlap_days": L, "segments": qs.segments(len(days), L), "stat_ver": qs.STAT_VERSION, "used_in_gate": True}
    for key, other in (("vs_rule", "baseline_rule"), ("vs_champion", "champion_same_batch")):
        a, b = preds.get("selected"), preds.get(other)
        if a is None or b is None:
            continue

        def diff(ix):
            pos = np.concatenate([where[int(t)] for t in ix])
            x, z = _auc(a[pos], yh[pos]), _auc(b[pos], yh[pos])
            return None if x is None or z is None else x - z
        est = diff(range(len(days)))
        ci = None if est is None else qs.block_stat_ci(len(days), diff, L, est, n_boot=400)
        out[key] = {"diff": None if est is None else round(est, 4),
                    "ci95": [None, None] if ci is None else [round(ci[0], 4), round(ci[1], 4)]}
    return out


def _ci_gate(auc_diff, has_incumbent) -> list:
    """★ 2026-12-31 B4：回傳沒通過的原因（空清單＝通過）。下緣 ≤ 0 或算不出區間都不通過，不當成有把握。"""
    out = []
    for key, name in (("vs_rule", "規則基準"),) + ((("vs_champion", "現任"),) if has_incumbent else ()):
        lo, hi = ((auc_diff or {}).get(key) or {}).get("ci95") or (None, None)
        if lo is None:
            out.append(f"和{name}的 AUC 差算不出 95% 區間（封存段的獨立區段太少或計算失敗）")
        elif lo <= 0:
            out.append(f"和{name}的 AUC 差 95% 區間 {lo}～{hi}，下緣沒有大於 0")
    return out


def _challengers_m03(ds, k, embargo_days, incumbent):
    """★ 2026-11-11 M03 第一刀（並列對照、不改現行行為）：內層 dev 折選模、外層封存只評一次。

    審查 M03 指出：run_challengers 對**所有**設定算 holdout_auc 後排序＝holdout 同時被用來
    「選模型」與「評估」，且與 get_champion 存的舊 holdout_auc 比較＝不同資料期間不可比。

    本協定（與現行 entries/recommendation 並列、預設不切換——切換需使用者核准）：
      - 封存邊界按**日**對齊（最近 ~20% 交易日為封存段，整日不拆；無 bar_date 樣本整組排除）。
      - 內層：各設定只看 dev 段的日期感知 purged OOF 指標（_walkforward_eval_dated）排名選模，
        選模過程完全不接觸封存段。
      - 外層：封存段只評**被選中者＋規則基準＋現任 champion 設定**（同一批封存樣本重評，
        不拿舊期間的 champ holdout_auc 來比），各一次。
      - 晉升建議附校準（brier）、淨 R、樣本量；仍為人工核准、不自動晉升。
      - 誠實標示：這段 holdout 已被歷次執行反覆查看，依審查應視為「開發測試資料」；
        真正封存區需上線後新累積、未被任何挑選查看過的樣本（缺口）。
    """
    parsed, y, scores, rmult = ds["parsed"], ds["y"], ds["score"], ds["rmult"]
    bd = ds.get("bar_dates") or []
    ed = ds.get("end_dates") or []
    n = len(parsed)
    ek = ds.get("end_known") or [True] * n
    days = sorted({d for d in bd if d})
    kk_ = max(2, k)
    if len(days) < kk_ + 2:        # dev 要能切 k+1 塊、封存段至少 1 日
        return {"ok": False, "reason": "too_few_days", "n_days": len(days)}
    n_dev_days = min(len(days) - 1, max(kk_ + 1, int(round(len(days) * (1 - HOLDOUT_FRAC)))))
    dev_days = set(days[:n_dev_days])
    hold_first = days[n_dev_days]
    dev_idx = [i for i in range(n) if bd[i] in dev_days]
    hold_idx = [i for i in range(n) if bd[i] and bd[i] >= hold_first]
    excluded_undated = n - len(dev_idx) - len(hold_idx)
    hold_days_cnt = len(days) - n_dev_days
    if not dev_idx or not hold_idx:
        return {"ok": False, "reason": "empty_split"}
    _i = np.array(dev_idx)
    p_dev = [parsed[i] for i in dev_idx]
    bd_dev = [bd[i] for i in dev_idx]
    ed_dev = [ed[i] for i in dev_idx]
    ek_dev = [ek[i] for i in dev_idx]
    y_dev, s_dev, r_dev = y[_i], scores[_i], rmult[_i]

    # ── 內層：dev 段日期感知 OOF 排名（選模不碰封存段）──
    inner = []
    for cfg in _COMPETITION_CONFIGS:
        try:
            ev = _walkforward_eval_dated(p_dev, y_dev, s_dev, r_dev, bd_dev, ed_dev, ek_dev,
                                         k=k, l2=cfg["l2"], mode=cfg["mode"],
                                         embargo_days=embargo_days)
        except Exception as e:
            ev = {"ok": False, "error": str(e)}
        inner.append({"id": cfg["id"], "label": cfg["label"], "mode": cfg["mode"], "l2": cfg["l2"],
                      "dev_auc": ev.get("model_auc"), "dev_brier": ev.get("brier"),
                      "dev_n_eval": ev.get("n_eval"), "dev_ok": bool(ev.get("ok"))})
    inner.sort(key=lambda e: (-(e["dev_auc"] if e["dev_auc"] is not None else -1.0),
                              (e["dev_brier"] if e["dev_brier"] is not None else 9.0)))
    for i, e in enumerate(inner):
        e["dev_rank"] = i + 1
    selected = next((e for e in inner if e["dev_auc"] is not None), None)

    # ── 外層：封存段只評一次（選中者＋規則基準＋現任 champion 同批重評）──
    eo_all = [_date_ord(d) for d in ed]
    hcut = _date_ord(hold_first)
    if hcut is not None:
        hcut -= embargo_days

    def _sealed_eval(l2, mode, name):
        n_q = sum(1 for i in dev_idx if (not ek[i]) or eo_all[i] is None)      # M02 隔離
        tr = [i for i in dev_idx if ek[i] and eo_all[i] is not None
              and (hcut is None or eo_all[i] < hcut)]                          # purge 跨界標籤
        n_p = len(dev_idx) - n_q - len(tr)
        if not tr:
            return None
        sel = [parsed[i] for i in tr]
        keys, use_score = _apply_mode(*_select_keys(sel), mode)
        if not keys and not use_score:
            return None
        med, score_med = _fit_prep(sel, keys, use_score)
        Xtr, _ = _build_X(sel, keys, use_score, med, score_med)
        Xho, _ = _build_X([parsed[i] for i in hold_idx], keys, use_score, med, score_med)
        Xtr_s, mean, std = _standardize(Xtr)
        w, b = _fit_logreg(Xtr_s, y[np.array(tr)], l2=l2)
        Xho_s, _, _ = _standardize(Xho, mean, std)
        ph = _sigmoid(Xho_s @ w + b)
        preds[name] = ph
        yh = y[np.array(hold_idx)]
        rh = rmult[np.array(hold_idx)]
        auc = _auc(ph, yh)
        selm = ph > 0.5
        sn = int(selm.sum())
        _pm = _prob_metrics(ph, yh)          # ★ 2026-12-21：只報告，不進晉升閘門
        return {"auc": round(auc, 4) if auc is not None else None,
                "brier": round(float(np.mean((ph - yh) ** 2)), 4),
                "log_loss": _pm["log_loss"], "pr_auc": _pm["pr_auc"],
                "sel_net_r": round(float(rh[selm].mean()), 3) if sn >= 1 else None, "sel_n": sn,
                "n_train": len(tr), "n_purged": n_p, "n_quarantined": n_q}

    # ★ 2026-12-20 審查 M01：三方各自評估、各自記錄失敗原因（原本同一個 try，基準一出錯就把空值當成達標）。
    inc = incumbent or {"state": "first_use"}
    inc_state = inc.get("state")
    champ_cfg = (next((c for c in _COMPETITION_CONFIGS if c["id"] == inc.get("config_id")), None)
                 if inc_state == "readable" else None)
    sealed = {"selected": None, "baseline_rule": None, "champion_same_batch": None}
    preds = {}
    sealed_err = {}
    parties = [("baseline_rule", 1.0, "rule")]
    if selected is not None:
        parties.insert(0, ("selected", selected["l2"], selected["mode"]))
    if champ_cfg is not None:
        parties.append(("champion_same_batch", champ_cfg["l2"], champ_cfg["mode"]))
    for name, l2_, mode_ in parties:
        try:
            sealed[name] = _sealed_eval(l2_, mode_, name)
        except Exception as e:
            logger.warning(f"_challengers_m03 sealed {name}: {e}")
            sealed_err[name] = str(e)[:200]

    gates_ok = (len(hold_idx) >= MIN_HOLDOUT and hold_days_cnt >= MIN_HOLDOUT_DAYS)
    sa = (sealed["selected"] or {}).get("auc")
    ba = (sealed["baseline_rule"] or {}).get("auc")
    ca = (sealed["champion_same_batch"] or {}).get("auc")
    yh_all = y[np.array(hold_idx)]
    single_class = bool(len(yh_all)) and float(yh_all.min()) == float(yh_all.max())
    # 必要比較是否齊全（缺任何一項都不可推薦、不可採用）
    blocks = []
    if not gates_ok:
        blocks.append(f"資料不足（封存段 {len(hold_idx)} 筆／{hold_days_cnt} 個交易日，"
                      f"需 ≥{MIN_HOLDOUT} 筆且 ≥{MIN_HOLDOUT_DAYS} 個交易日）")
    if single_class:
        blocks.append("封存段只有單一類別（全勝或全負），AUC 無法定義，無法比較")
    if selected is None:
        blocks.append("內層無法選模")
    elif sa is None and not single_class:
        blocks.append("入選者封存段評估失敗" + ("：" + sealed_err["selected"] if "selected" in sealed_err else ""))
    if ba is None and not single_class:
        blocks.append("規則基準比較失敗" + ("：" + sealed_err["baseline_rule"] if "baseline_rule" in sealed_err
                                    else "（無法計算 AUC）"))
    if inc_state == "read_error":
        blocks.append("現任模型狀態讀取失敗（" + str(inc.get("reason") or "原因不明") + "），無法確認是否需要同批比較")
    elif inc_state == "unknown_config":
        blocks.append("現任模型的設定不明（" + str(inc.get("reason") or "") + "），無法同批重評")
    elif inc_state == "readable" and ca is None and not single_class:
        blocks.append("現任模型同批重評失敗" + ("：" + sealed_err["champion_same_batch"]
                                        if "champion_same_batch" in sealed_err else "（無法計算 AUC）"))
    elif inc_state not in ("first_use", "readable"):
        blocks.append("現任模型狀態不明")
    comparison_ok = not blocks
    auc_diff = _report_only(_sealed_auc_diff, ds, hold_idx, preds)
    if not gates_ok:
        rec = {"promote": None, "reason": blocks[0] + "，不建議晉升"}
    elif not comparison_ok:
        rec = {"promote": None, "reason": "；".join(blocks) + "。必要比較沒有完成，不建議晉升"}
    else:
        beat_rule = sa - ba >= PROMOTE_MARGIN
        beat_champ = (inc_state == "first_use") or (sa - ca >= PROMOTE_MARGIN)
        unsure = _ci_gate(auc_diff, inc_state != "first_use") if beat_rule and beat_champ else []
        if unsure:
            rec = {"promote": None, "reason": "封存段的差距可能只是運氣：" + "；".join(unsure) + "，維持不變"}
        elif beat_rule and beat_champ:
            rec = {"promote": selected["id"],
                   "reason": "內層 dev 折選出、封存段比較勝過規則基準" + ("" if inc_state == "first_use" else "與現任（同批重評）")
                             + ("（已確認目前沒有現任模型）" if inc_state == "first_use" else "")
                             + "；仍需站主手動核准採用"}
        else:
            rec = {"promote": None, "reason": "封存段比較未明顯優於規則基準或現任（同批重評），維持不變"}
    return {"ok": True, "inner_dev_rank": inner, "selected_id": (selected or {}).get("id"),
            "sealed_once": sealed, "sealed_errors": sealed_err,
            "sealed_maturity": _report_only(_sealed_maturity, ds, hold_idx, preds),
            "auc_diff": auc_diff,
            "recommendation": rec, "gates_ok": gates_ok,
            "comparison_ok": comparison_ok, "block_reasons": blocks,
            "promotable": bool(comparison_ok and rec.get("promote")),
            "incumbent": {kk: inc.get(kk) for kk in ("state", "reason", "config_id", "source", "fingerprint")},
            "protocol": {"split": "day_aligned_holdout", "selection": "inner_dev_oof_only",
                         "dev_days": n_dev_days, "holdout_days": hold_days_cnt,
                         "holdout_first": hold_first, "n_dev": len(dev_idx),
                         "n_holdout": len(hold_idx), "excluded_undated": excluded_undated,
                         "embargo_days": embargo_days},
            "holdout_note": "本輪只比較入選者與對照（規則基準、現任同批重評），這段資料過去已查看"
                            "（最近約 20% 交易日，每按一次評估就再看一次），依審查應視為「開發測試資料」，"
                            "不是從未看過的封存資料；真正封存區需上線後新累積、未被任何挑選查看過的樣本（缺口，"
                            "另行估工）。attempts 為歷來查看次數。"}


def _canon_hash(obj, n=16) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                                     default=str).encode("utf-8")).hexdigest()[:n]


def _data_version(ds) -> dict:
    """★ M05：資料版本＝列數＋最後決策日＋成熟標籤截止＋內容雜湊（新增一列、同筆標籤修訂都會改變）。"""
    parsed = ds.get("parsed") or []
    bd = list(ds.get("bar_dates") or [])
    ed = list(ds.get("end_dates") or [])
    ek = list(ds.get("end_known") or [])
    rm = list(ds.get("rmult") if ds.get("rmult") is not None else [])
    h = hashlib.sha256()
    for i, (f, sc) in enumerate(parsed):
        rec = [bd[i] if i < len(bd) else None, ed[i] if i < len(ed) else None,
               bool(ek[i]) if i < len(ek) else None,
               float(rm[i]) if i < len(rm) else None, sc, sorted((f or {}).items())]
        h.update(json.dumps(rec, separators=(",", ":"), default=str).encode("utf-8"))
        h.update(b"\n")
    known = [ed[i] for i in range(len(ed)) if ed[i] and (bool(ek[i]) if i < len(ek) else True)]
    return {"n_rows": len(parsed), "last_decision_date": max((d for d in bd if d), default=None),
            "label_cutoff": max(known, default=None), "content_hash": h.hexdigest()[:24],
            "target": ds.get("target", "research"), "direction": ds.get("direction", "buy")}


def _config_set_id(k, embargo_days) -> str:
    return _canon_hash({"configs": _COMPETITION_CONFIGS, "k": k, "embargo": embargo_days,
                        "holdout_frac": HOLDOUT_FRAC, "min_holdout": MIN_HOLDOUT,
                        "min_holdout_days": MIN_HOLDOUT_DAYS, "margin": PROMOTE_MARGIN, "auc_diff_ci_low": 0,
                        "min_samples": MIN_SAMPLES, "min_coverage": MIN_COVERAGE,
                        "exclude": sorted(_EXCLUDE_KEYS)})


def _config_for(mode, l2):
    c = next((c for c in _COMPETITION_CONFIGS if c["mode"] == mode and float(c["l2"]) == float(l2)), None)
    return c["id"] if c else None


def _read_incumbent_raw():
    """一次讀現任 champion 中繼資料與影子權重；正式 store 用單一 SELECT（同一快照）。回 (cst, cval, mst, mval)。"""
    from state_store import store
    rm = getattr(store, "read_metas", None)
    if callable(rm):
        st, vals = rm([CHAMPION_KEY, META_KEY])
        if st != "ok":
            return "error", None, "error", None
        return (("ok", vals[CHAMPION_KEY]) if CHAMPION_KEY in vals else ("missing", None)) + \
            (("ok", vals[META_KEY]) if META_KEY in vals else ("missing", None))
    cst, cval = store.read_meta(CHAMPION_KEY)
    mst, mval = store.read_meta(META_KEY)
    return cst, cval, mst, mval


def _read_incumbent() -> dict:
    """★ 2026-12-20 審查 M01：現任狀態四分——first_use（確認沒有現任）／readable（可同批重評）／
    read_error（讀不到或版本不一致）／unknown_config（設定不明）。只有 first_use 才可省略現任比較。"""
    try:
        cst, cval, mst, mval = _read_incumbent_raw()
    except Exception as e:
        logger.warning(f"_read_incumbent: {e}")
        return {"state": "read_error", "reason": "讀取例外", "fingerprint": "read_error", "champion": None}
    fp = _canon_hash([cst, cval, mst, mval])
    base = {"fingerprint": fp, "champion": cval if (cst == "ok" and isinstance(cval, dict)) else None,
            "_raw": (cval if cst == "ok" else None, mval if mst == "ok" else None)}
    ids = {c["id"] for c in _COMPETITION_CONFIGS}
    if cst == "error" or mst == "error":
        return {**base, "state": "read_error", "reason": "資料庫讀取失敗", "fingerprint": "read_error:" + fp}
    if cst == "ok":
        if not isinstance(cval, dict):
            return {**base, "state": "unknown_config", "reason": "現任中繼資料格式不明"}
        cid = cval.get("config_id")
        if cid not in ids:
            return {**base, "state": "unknown_config", "reason": f"設定 {cid} 不在目前的參賽設定中"}
        mv = mval.get("version_id") if (mst == "ok" and isinstance(mval, dict)) else None
        cv = cval.get("version_id")
        if mv and cv and mv != cv:
            return {**base, "state": "read_error", "reason": "權重與中繼資料版本不一致"}
        return {**base, "state": "readable", "config_id": cid, "source": "champion"}
    if mst != "ok" or not isinstance(mval, dict) or not mval.get("keys"):
        return {**base, "state": "first_use", "source": None}
    cid = mval.get("config_id")
    if cid in ids:
        return {**base, "state": "readable", "config_id": cid, "source": "training"}
    return {**base, "state": "unknown_config",
            "reason": "影子評分正在使用一份沒有記錄設定的訓練模型（可重新訓練一次補上設定）"}


def get_champion() -> Optional[dict]:
    """目前已採用的 champion 中繼資料（不含權重；權重在 META_KEY）。無則回 None。"""
    try:
        from state_store import store
        st, c = store.read_meta(CHAMPION_KEY)
        return c if (st == "ok" and isinstance(c, dict)) else None
    except Exception as e:
        logger.warning(f"get_champion: {e}")
        return None


def _ds_subset(ds, idx):
    a = np.array(idx, dtype=int)
    out = dict(ds)
    out.update({"parsed": [ds["parsed"][i] for i in idx], "y": ds["y"][a], "score": ds["score"][a],
                "rmult": ds["rmult"][a], "bar_dates": [ds["bar_dates"][i] for i in idx],
                "end_dates": [ds["end_dates"][i] for i in idx],
                "end_known": [(ds.get("end_known") or [True] * ds["n"])[i] for i in idx], "n": len(idx)})
    if ds.get("fill"):
        out["fill"] = [ds["fill"][i] for i in idx]
    return out


def _legacy_ranked(ds, k, embargo_days, champ):
    """舊 holdout 排名口徑（只當對照／診斷）。"""
    n = ds["n"]
    if n < 2:
        return {"dev_n": 0, "n_holdout": 0, "hold_days": 0, "gates_ok": False, "base_auc": None, "entries": [],
                "rec": {"promote": None, "reason": "舊口徑可用資料不足"}}
    dev_n = max(1, int(round(n * (1 - HOLDOUT_FRAC))))
    n_holdout = n - dev_n
    hold_days = len(set(d for d in ds["bar_dates"][dev_n:] if d))
    base = _eval_config(ds, dev_n, k, 1.0, "rule", embargo_days)
    base_auc = base["holdout_auc"]
    entries = []
    for cfg in _COMPETITION_CONFIGS:
        ev = _eval_config(ds, dev_n, k, cfg["l2"], cfg["mode"], embargo_days)
        entries.append({"id": cfg["id"], "label": cfg["label"], "mode": cfg["mode"], "l2": cfg["l2"],
                        "dev_auc": round(ev["dev_auc"], 4) if ev["dev_auc"] is not None else None,
                        "holdout_auc": round(ev["holdout_auc"], 4) if ev["holdout_auc"] is not None else None,
                        "holdout_brier": ev["holdout_brier"], "n_features": ev["n_features"]})
    entries.sort(key=lambda e: -(e["holdout_auc"] if e["holdout_auc"] is not None else -1))
    for i, e in enumerate(entries):
        e["rank"] = i + 1
    gates_ok = (n_holdout >= MIN_HOLDOUT and hold_days >= MIN_HOLDOUT_DAYS)
    champ_auc = (champ or {}).get("holdout_auc")
    top = entries[0] if entries else None
    if not gates_ok:
        rec = {"promote": None, "reason": f"資料不足（holdout {n_holdout} 筆／{hold_days} 個交易日，"
               f"需 ≥{MIN_HOLDOUT} 筆且 ≥{MIN_HOLDOUT_DAYS} 個交易日），為避免過擬合不建議晉升"}
    elif top and top["holdout_auc"] is not None:
        beat_champ = (champ_auc is None) or (top["holdout_auc"] - champ_auc >= PROMOTE_MARGIN)
        beat_rule = (base_auc is None) or (top["holdout_auc"] - base_auc >= PROMOTE_MARGIN)
        if beat_champ and beat_rule:
            rec = {"promote": top["id"], "reason": "通過資料關卡，且在獨立 holdout 上勝過現任 champion 與規則基準"}
        else:
            rec = {"promote": None, "reason": "未明顯優於現任 champion 或規則基準，維持不變"}
    else:
        rec = {"promote": None, "reason": "holdout 無法評估"}
    return {"dev_n": dev_n, "n_holdout": n_holdout, "hold_days": hold_days, "gates_ok": gates_ok,
            "base_auc": base_auc, "entries": entries, "rec": rec}


def _record_disclosure(dv, holdout_first, protocol):
    """★ 2026-12-20 審查 M07：按資料版本記錄揭露事件。回 (disclosure 摘要, 累計查看次數或 None)。
    - 同一資料版本重開：只加查看次數，不新增事件；資料滾動（版本改變）才新增事件。
    - 讀不到舊紀錄：不寫（原本會把計數覆寫成 1，抹掉歷史）；寫入失敗：照實標 recorded=False、次數回 None。"""
    try:
        from state_store import store
        st, att = store.read_meta(_M03_ATTEMPTS_KEY)
        if st == "error":
            return {"recorded": False, "reason": "無法讀取查看紀錄，為免覆寫歷史本次不寫入"}, None
        att = att if (st == "ok" and isinstance(att, dict)) else {}
        views = int(att.get("count", 0) or 0) + 1
        events = [e for e in (att.get("events") or []) if isinstance(e, dict)]
        now = _now_tw()
        h = dv.get("content_hash")
        ev = next((e for e in events if e.get("data_version") == h), None)
        n_versions = int(att.get("n_versions", 0) or 0)
        if ev is None:
            ev = {"data_version": h, "n_rows": dv.get("n_rows"), "last_decision_date": dv.get("last_decision_date"),
                  "label_cutoff": dv.get("label_cutoff"), "holdout_first": holdout_first,
                  "protocol": protocol, "first_at": now, "views": 0}
            events.append(ev)
            n_versions += 1
        ev["views"] = int(ev.get("views", 0)) + 1
        ev["last_at"] = now
        rec = {"count": views, "last_at": now, "n_versions": n_versions, "events": events[-100:]}
        if "events" not in att and att.get("count"):
            rec["views_before_versioning"] = int(att.get("count") or 0)    # 12/20 前只有總次數、沒有分版本紀錄
        elif att.get("views_before_versioning") is not None:
            rec["views_before_versioning"] = att.get("views_before_versioning")
        if not store.set_meta(_M03_ATTEMPTS_KEY, rec):
            return {"recorded": False, "reason": "查看紀錄寫入失敗（下次評估會重試）"}, None
        return {"recorded": True, "n_versions": n_versions, "this_version_views": ev["views"],
                "this_version_first_at": ev["first_at"]}, views
    except Exception as e:
        logger.warning(f"_record_disclosure: {e}")
        return {"recorded": False, "reason": "查看紀錄寫入例外"}, None


def _now_tw() -> str:
    """台北時間字串（紀錄用）。"""
    import datetime as _dt
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")


def run_challengers(k: int = 5, embargo_days: int = EMBARGO_DAYS) -> dict:
    """半自動挑戰者評估。主口徑（2026-11-12 使用者核准切換）＝M03 協定：內層 dev 折選模（日期感知
    purged OOF、不碰封存段）、封存段只評一次（選中者＋規則基準＋現任 champion 同批重評）。
    舊 holdout 排名口徑（選模與評估同批＝審查 M03 指出的缺陷）降為 legacy_holdout_ranked 對照；
    m03 不可用時誠實退回舊口徑並明標。仍為人工核准、不自動晉升。"""
    ds = build_dataset()
    if not ds.get("ok"):
        return {"ok": False, "reason": ds.get("reason", "insufficient"), "n": ds.get("n", 0),
                "min_samples": MIN_SAMPLES}
    n = ds["n"]
    incumbent = _read_incumbent()                 # ★ M01：現任狀態分 first_use／readable／read_error／unknown_config
    champ = incumbent.get("champion")
    # ★ 2026-11-12 M03 協定切換（使用者核准「一和二可以做」）：m03 成為主口徑——
    #   內層 dev 折選模（不碰封存段）、封存段只比較入選者與對照（選中者＋規則基準＋現任同批重評）。
    #   舊「所有設定算 holdout_auc 後排序」口徑（審查 M03 指出的缺陷：選模與評估同批）降為
    #   legacy_holdout_ranked 對照；m03 不可用（交易日太少等）時誠實退回 legacy 並明標。
    try:
        m03 = _challengers_m03(ds, k, embargo_days, incumbent)
    except Exception as e:
        logger.warning(f"run_challengers m03: {e}")
        m03 = {"ok": False, "error": str(e)}
    # ★ 2026-12-20 審查 M07：舊排名口徑不得讀新封存段——M03 可用時，舊口徑只在 dev 段（封存首日之前）上算。
    legacy_scope = "all_rows_fallback"
    ds_l = ds
    if m03.get("ok"):
        hf = (m03.get("protocol") or {}).get("holdout_first")
        idx = [i for i, d in enumerate(ds["bar_dates"]) if d and hf and d < hf]
        ds_l = _ds_subset(ds, idx)
        legacy_scope = "dev_only"
    try:
        lg = _legacy_ranked(ds_l, k, embargo_days, champ)
    except Exception as e:
        logger.warning(f"run_challengers legacy: {e}")
        lg = {"dev_n": 0, "n_holdout": 0, "hold_days": 0, "gates_ok": False, "base_auc": None, "entries": [],
              "rec": {"promote": None, "reason": "舊口徑無法計算"}}
    dev_n, n_holdout, hold_days = lg["dev_n"], lg["n_holdout"], lg["hold_days"]
    gates_ok, base_auc, entries, rec = lg["gates_ok"], lg["base_auc"], lg["entries"], lg["rec"]
    # ★ 2026-12-20 審查 M07：揭露事件按資料版本記錄（同版本重開只加查看次數；讀不到紀錄時不覆寫歷史）。
    dv = _data_version(ds)
    disc, views = _record_disclosure(dv, (m03.get("protocol") or {}).get("holdout_first"),
                                     "m03" if m03.get("ok") else "legacy_fallback")
    m03["attempts"] = views
    m03["disclosure"] = disc
    legacy = {"dev_n": dev_n, "n_holdout": n_holdout, "holdout_days": hold_days,
              "gates_ok": gates_ok, "scope": legacy_scope, "n_rows_used": ds_l.get("n"),
              "baseline_holdout_auc": round(base_auc, 4) if base_auc is not None else None,
              "entries": entries, "recommendation": rec,
              "note": "舊口徑：所有設定算 holdout_auc 後排序＝選模與評估同一批封存樣本"
                      "（審查 M03 指出的缺陷）；2026-11-12 起僅供對照、不再是主口徑。"
                      + ("2026-12-20 起只在 dev 段上算，不讀新封存段。" if legacy_scope == "dev_only" else "")}
    out = {"ok": True, "n": n, "direction": ds.get("direction", "buy"),
           "embargo_days": embargo_days, "champion": champ, "m03": m03,
           "evaluated_at": _now_tw()}
    if m03.get("ok"):
        p = m03.get("protocol") or {}
        out.update({
            "protocol_default": "m03_inner_dev_sealed_once",
            "gates_ok": m03.get("gates_ok"),
            "comparison_ok": bool(m03.get("comparison_ok")),
            "promotable": bool(m03.get("promotable")),
            "block_reasons": list(m03.get("block_reasons") or []),
            "recommendation": m03.get("recommendation"),
            "entries": [{**e, "rank": e.get("dev_rank")} for e in (m03.get("inner_dev_rank") or [])],
            "dev_n": p.get("n_dev"), "n_holdout": p.get("n_holdout"),
            "holdout_days": p.get("holdout_days"),
            "baseline_holdout_auc": ((m03.get("sealed_once") or {}).get("baseline_rule") or {}).get("auc"),
            "legacy_holdout_ranked": legacy,
            "m03_note": "主口徑＝M03 協定（內層 dev 折選模、封存段本輪只比較入選者與對照、champion 同批重評；"
                        "2026-11-12 使用者核准切換）；legacy_holdout_ranked 為舊缺陷口徑對照。"})
    else:
        # ★ 2026-12-20 審查 M04：主要協定失敗時，舊排名只當診斷——推薦清空、不可採用（後端採用 API 也會再擋）。
        out.update({
            "protocol_default": "legacy_holdout_ranked",
            "gates_ok": gates_ok, "comparison_ok": False, "promotable": False,
            "block_reasons": ["主要評估協定（M03）不可用，舊排名只供診斷、不可採用"],
            "legacy_recommendation": rec,
            "recommendation": {"promote": None,
                               "reason": "主要評估協定（M03）不可用，舊排名只供診斷、不可採用（舊排名原本的判斷："
                                         + str(rec.get("reason") or "") + "）"},
            "entries": entries,
            "dev_n": dev_n, "n_holdout": n_holdout, "holdout_days": hold_days,
            "baseline_holdout_auc": round(base_auc, 4) if base_auc is not None else None,
            "m03_note": "M03 協定不可用（" + str(m03.get("reason") or m03.get("error") or "原因不明")
                        + "），本次使用舊 holdout 排名口徑（不是新主口徑的數字）。"})
    # ★ 2026-12-20 審查 M05：不可變評估編號——資料版本＋程式版本＋設定＋推薦＋現任指紋；採用時後端重算比對。
    rec_final = out.get("recommendation") or {}
    evaluation = {"data_version": dv, "code_version": _CODE_VERSION,
                  "config_set_id": _config_set_id(k, embargo_days),
                  "recommendation_id": f"{rec_final.get('promote') or 'none'}:"
                                       f"{'promotable' if out.get('promotable') else 'not_promotable'}",
                  "incumbent_fingerprint": incumbent.get("fingerprint") or "none"}
    out["evaluation_id"] = "ev_" + _canon_hash(evaluation, 20)
    out["evaluation"] = evaluation
    out["incumbent"] = {kk: incumbent.get(kk) for kk in ("state", "reason", "config_id", "source", "fingerprint")}
    return out


_PROMOTE_LOCK = threading.Lock()


def _stale(reason, current=None):
    return {"ok": False, "code": "stale_evaluation", "reason": reason, "current_evaluation_id": current}


def promote_champion(config_id: str, evaluation_id: Optional[str] = None) -> dict:
    """站主手動採用某挑戰者為新 champion：先驗證資料關卡（不過就拒絕），通過才用全資料重訓該設定、
    寫入 META_KEY（供 shadow 平行評分）與 CHAMPION_KEY（中繼資料）。不自動、不影響即時訊號。
    ★ 2026-12-20 審查 M01／M04／M05／M06：
      - 後端最後再判斷一次「允許採用」（promotable），必要比較缺任一項就拒絕；
      - 必須帶 evaluation_id，重算後不一致（資料新增／標籤修訂／現任已變）回 stale，不靜默套用新樣本；
      - 同一評估重複點選冪等；同時兩次採用只寫一次（行程鎖＋交易內比對現任）；
      - 權重與中繼資料同一筆交易寫入，讀者只看得到完整舊版或完整新版。"""
    cfg = next((c for c in _COMPETITION_CONFIGS if c["id"] == config_id), None)
    if not cfg:
        return {"ok": False, "reason": "unknown_config"}
    if not _PROMOTE_LOCK.acquire(blocking=False):
        return {"ok": False, "code": "busy", "reason": "另一個採用動作正在進行，請稍候重新整理再看結果"}
    try:
        return _promote_locked(cfg, config_id, evaluation_id)
    finally:
        _PROMOTE_LOCK.release()


def _write_bundle(store, items: dict, expect: dict) -> str:
    """M06：正式 store 用單一交易；沒有交易式寫入的替身才逐筆寫入、第二筆失敗就還原第一筆。"""
    fn = getattr(store, "write_metas_atomic", None)
    if callable(fn):
        return fn(items, expect)
    pst, prev_model = store.read_meta(META_KEY)
    if pst == "error":
        return "error_no_restore_point"
    if not store.set_meta(META_KEY, items[META_KEY]):
        return "error"
    if CHAMPION_KEY in items and not store.set_meta(CHAMPION_KEY, items[CHAMPION_KEY]):
        restored = store.set_meta(META_KEY, prev_model)
        logger.error(f"promote_champion: champion 中繼資料寫入失敗，模型權重{'已還原' if restored else '還原也失敗'}")
        return "error_restored" if restored else "error_restore_failed"
    return "ok"


def _promote_locked(cfg, config_id, evaluation_id):
    # 冪等：同一份評估已經採用過同一設定 → 直接回成功，不重寫
    if evaluation_id:
        inc0 = _read_incumbent()
        ch0 = inc0.get("champion") or {}
        if inc0.get("state") == "readable" and ch0.get("evaluation_id") == evaluation_id \
                and ch0.get("config_id") == config_id:
            return {"ok": True, "idempotent": True, "champion": ch0, "reason": "這份評估已經採用過，未重複寫入"}
    res = run_challengers()
    if not res.get("ok"):
        return {"ok": False, "reason": res.get("reason", "insufficient")}
    if not res["gates_ok"]:
        return {"ok": False, "reason": "資料未通過關卡，為避免過擬合拒絕晉升", "detail": res["recommendation"]["reason"]}
    # ★ 2026-12-05 稽核 F-07：硬關卡——只能採用「本次評估推薦晉升」的設定。
    rec_id = (res.get("recommendation") or {}).get("promote")
    if rec_id != config_id:
        return {"ok": False, "reason": "此設定不是本次評估推薦晉升的設定，拒絕晉升",
                "detail": (res.get("recommendation") or {}).get("reason"), "recommended": rec_id}
    if res.get("promotable") is not True:
        return {"ok": False, "code": "not_promotable", "reason": "本次評估的必要比較沒有完成，拒絕晉升",
                "detail": "；".join(res.get("block_reasons") or [])}
    if not evaluation_id:
        return {"ok": False, "code": "missing_evaluation", "reason": "缺少評估編號，請先按「挑戰者評估」看完結果再採用"}
    if res.get("evaluation_id") != evaluation_id:
        return _stale("評估後資料或現任模型已變動，這份評估已過期，請重新評估後再決定", res.get("evaluation_id"))
    ds = build_dataset()
    if not ds.get("ok"):
        return {"ok": False, "reason": "insufficient"}
    ev_meta = res.get("evaluation") or {}
    if _data_version(ds) != ev_meta.get("data_version"):
        return _stale("重訓前資料又有變動，請重新評估後再決定", None)
    inc = _read_incumbent()
    if inc.get("fingerprint") != ev_meta.get("incumbent_fingerprint"):
        return _stale("重訓前現任模型已變動，請重新評估後再決定", None)
    ev = _walkforward_eval(ds["parsed"], ds["y"], ds["score"], ds["rmult"], k=5, l2=cfg["l2"], mode=cfg["mode"])
    entry = next((e for e in res["entries"] if e["id"] == config_id), {})
    # ★ 2026-11-12 M03 切換：champion 中繼資料改用 m03 口徑的誠實數字——封存段評估只對
    # 「被選中者」做過，晉升者若非選中者則無封存數字（存 None，不冒用 dev 數字假裝）。
    m03r = res.get("m03") or {}
    sealed_sel = ((m03r.get("sealed_once") or {}).get("selected")
                  if config_id == m03r.get("selected_id") else None)
    holdout_auc = (sealed_sel or {}).get("auc") if m03r.get("ok") else entry.get("holdout_auc")
    try:
        from state_store import store
        trained_at = _now_tw()
        raw_c, raw_m = inc.get("_raw") or (None, None)
        extra = {"trained_at": trained_at, "n": ds["n"], "model_auc": holdout_auc,
                 "baseline_auc": res.get("baseline_holdout_auc"),
                 "source": "promotion", "config_id": config_id, "evaluation_id": evaluation_id}
        if ev.get("prep"):       # ★ M02：保存補值與轉換版本
            model = _model_payload(ev["prep"], ev["w"], ev["b"], **extra)
        else:
            model = {"keys": ev["cols"], "mean": ev["mean"].tolist(), "std": ev["std"].tolist(),
                     "w": ev["w"].tolist(), "b": float(ev["b"]), **extra}
        vid = "mv_" + _canon_hash(model)
        model["version_id"] = vid
        champ = {"config_id": config_id, "label": cfg["label"], "mode": cfg["mode"], "l2": cfg["l2"],
                 "holdout_auc": holdout_auc, "baseline_holdout_auc": res.get("baseline_holdout_auc"),
                 "dev_auc": entry.get("dev_auc"), "sealed_brier": (sealed_sel or {}).get("brier"),
                 "sealed_sel_net_r": (sealed_sel or {}).get("sel_net_r"),
                 "metric_note": ("m03 封存段評估（本輪只比較入選者與對照）" if m03r.get("ok")
                                 else "legacy holdout 排名口徑（m03 不可用時退回）"),
                 "n": ds["n"], "n_holdout": res["n_holdout"], "promoted_at": trained_at,
                 "version_id": vid, "evaluation_id": evaluation_id,
                 "data_version": ev_meta.get("data_version"),
                 "previous_version_id": raw_m.get("version_id") if isinstance(raw_m, dict) else None}
        wr = _write_bundle(store, {META_KEY: model, CHAMPION_KEY: champ},
                           {CHAMPION_KEY: raw_c, META_KEY: raw_m})
        if wr == "ok":
            return {"ok": True, "champion": champ}
        if wr == "conflict":
            return _stale("寫入當下現任模型已被變更，本次未寫入，請重新評估", None)
        if wr == "error_no_restore_point":
            return {"ok": False, "reason": "無法讀取目前的模型，為避免無法還原拒絕晉升"}
        if wr == "error_restored":
            return {"ok": False, "reason": "寫入失敗（模型已還原）"}
        if wr == "error_restore_failed":
            return {"ok": False, "reason": "寫入失敗，且模型還原失敗，請檢查資料庫"}
        return {"ok": False, "reason": "寫入失敗（模型未變更）"}
    except Exception as e:
        logger.error(f"promote_champion: {e}")
        return {"ok": False, "reason": "寫入失敗"}
