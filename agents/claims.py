"""型別化宣稱（PROPOSAL P3；ACCEPTANCE A08、A36）。

模型只能挑「宣稱類型＋參數＋evidence_id＋asserted（真／假）」。伺服器用證據重算：
- 重算結果與 asserted 不同 → 整份報告拒收（模型在說謊或讀錯）。
- 重算不出來（證據裡沒有這一項、日期缺漏）→ 降級為「無法驗證」，不當事實發布。
- 一致 → 由伺服器依範本產生中文句子。句子裡的日期、名稱全部來自證據與本機標籤表，
  不含任何模型給的文字。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Dict, Optional

from .snapshot import DATASET_LABELS, JOB_LABELS, SOURCE_LABELS

PROBLEM_JOB_STATES = frozenset({"late", "missing", "failed"})
DEGRADED_SOURCE_STATES = frozenset({"warn", "limited", "down"})


@dataclass(frozen=True)
class ClaimType:
    tool: str
    params: Dict[str, Dict[str, str]]         # 參數名 → 合法值表（值必須是表內的 key）
    evaluate: Callable[[Dict[str, Any], Dict[str, Any]], Optional[bool]]
    render: Callable[[Dict[str, Any], Dict[str, Any], bool], str]


def _item(data: Dict[str, Any], key: str, field: str, value: str) -> Optional[Dict[str, Any]]:
    for it in data.get(key) or []:
        if it.get(field) == value:
            return it
    return None


def _dates(data, p):
    it = _item(data, "items", "dataset", p["dataset"])
    if it is None or it.get("expected_date") is None or it.get("observed_date") is None:
        return None
    return date.fromisoformat(it["expected_date"]), date.fromisoformat(it["observed_date"])


def _ev_stale(data, p):
    d = _dates(data, p)
    return None if d is None else d[1] < d[0]


def _ev_current(data, p):
    d = _dates(data, p)
    return None if d is None else d[1] >= d[0]


def _ev_missing(data, p):
    it = _item(data, "items", "dataset", p["dataset"])
    if it is None or it.get("expected_date") is None:
        return None
    return it.get("observed_date") is None


def _job_state(data, p) -> Optional[str]:
    j = _item(data, "jobs", "job", p["job"])
    return None if j is None else j.get("state")


def _ev_job_problem(data, p):
    st = _job_state(data, p)
    return None if st is None else st in PROBLEM_JOB_STATES


def _ev_job_ok(data, p):
    st = _job_state(data, p)
    return None if st is None else st == "done"


def _ev_job_zero(data, p):
    st = _job_state(data, p)
    return None if st is None else st == "zero"


def _ev_source_degraded(data, p):
    s = _item(data, "sources", "code", p["source"])
    if s is None or s.get("state") == "unknown" or not s.get("samples"):
        return None                        # 這個來源本身沒有樣本 → 無法判斷（不看其他來源）
    return s["state"] in DEGRADED_SOURCE_STATES


def _ev_non_trading(data, p):
    today = data.get("today") or {}
    v = today.get("is_trading_day")
    return None if not isinstance(v, bool) else (not v)


# ── 中文範本（值全部來自證據與標籤表）────────────────────
_JOB_STATE_ZH = {"done": "已完成", "zero": "完成但零結果", "pending": "尚未到執行時間", "running": "執行中",
                 "late": "逾時未完成", "missing": "應執行但沒有紀錄", "not_applicable": "今天不需執行",
                 "failed": "執行失敗"}
_SOURCE_STATE_ZH = {"ok": "正常", "warn": "偶有失敗", "limited": "受限", "down": "無法連線", "unknown": "狀態不明"}


def _r_dataset(word_true, word_false):
    def r(data, p, asserted):
        it = _item(data, "items", "dataset", p["dataset"]) or {}
        label = DATASET_LABELS[p["dataset"]]
        exp = it.get("expected_date") or "—"
        obs = it.get("observed_date") or "—"
        head = word_true if asserted else word_false
        return f"「{label}」{head}（應有 {exp}，實際最新 {obs}）"
    return r


def _r_job(kind):
    def r(data, p, asserted):
        st = _job_state(data, p) or ""
        label = JOB_LABELS[p["job"]]
        state_zh = _JOB_STATE_ZH.get(st, "—")
        if kind == "problem":
            head = "有異常" if asserted else "沒有異常"
        elif kind == "ok":
            head = "已完成" if asserted else "不是「已完成」狀態"
        else:
            head = "為零結果" if asserted else "不是零結果"
        return f"排程「{label}」{head}（目前狀態：{state_zh}）"
    return r


def _r_source(data, p, asserted):
    s = _item(data, "sources", "code", p["source"]) or {}
    label = SOURCE_LABELS[p["source"]]
    head = "品質下降" if asserted else "品質正常"
    return (f"資料來源「{label}」{head}（狀態：{_SOURCE_STATE_ZH.get(s.get('state'), '—')}，"
            f"樣本 {s.get('samples', '—')}、失敗 {s.get('failures', '—')}）")


def _r_non_trading(data, p, asserted):
    d = (data.get("today") or {}).get("date") or "—"
    return f"{d} {'不是' if asserted else '是'}交易日"


_DS = {k: k for k in DATASET_LABELS}
_JOB = {k: k for k in JOB_LABELS}
_SRC = {k: k for k in SOURCE_LABELS}

CLAIM_TYPES: Dict[str, ClaimType] = {
    "dataset_stale": ClaimType("get_freshness", {"dataset": _DS}, _ev_stale, _r_dataset("落後", "沒有落後")),
    "dataset_current": ClaimType("get_freshness", {"dataset": _DS}, _ev_current, _r_dataset("已是最新", "不是最新")),
    "dataset_missing": ClaimType("get_freshness", {"dataset": _DS}, _ev_missing, _r_dataset("沒有任何觀測資料", "有觀測資料（是否落後另以最新日期判斷）")),
    "job_problem": ClaimType("get_job_health", {"job": _JOB}, _ev_job_problem, _r_job("problem")),
    "job_ok": ClaimType("get_job_health", {"job": _JOB}, _ev_job_ok, _r_job("ok")),
    "job_zero_result": ClaimType("get_job_health", {"job": _JOB}, _ev_job_zero, _r_job("zero")),
    "source_degraded": ClaimType("get_source_health", {"source": _SRC}, _ev_source_degraded, _r_source),
    "non_trading_day": ClaimType("get_freshness", {}, _ev_non_trading, _r_non_trading),
}


def check_params(ct: ClaimType, params: Any) -> bool:
    """參數必須剛好是宣告的那幾個 key，值必須在合法值表內。"""
    if not isinstance(params, dict) or set(params) != set(ct.params):
        return False
    return all(isinstance(params[k], str) and params[k] in allowed for k, allowed in ct.params.items())
