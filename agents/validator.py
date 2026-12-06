"""報告驗證器（PROPOSAL P3；ACCEPTANCE A07、A08、A36、A40）。

模型的最終輸出必須是嚴格 JSON：
    {"status": "answer" | "insufficient",
     "claims": [{"type", "params", "evidence_id", "asserted"}],
     "hypotheses": [{"text", "evidence_ids"}],
     "next_steps": [str]}

- claims：伺服器重算（claims.py）。任何一條與重算結果相反 → 整份拒收（FAILED claim_contradicted）。
- hypotheses／next_steps：唯一允許的自由文字，一律標「未驗證」，且不得含數字、量詞、比較詞、網址、標記。
  數字只能出現在伺服器依證據產生的 claim 句子裡。
- 最低證據不足、交易日證據不一致 → INSUFFICIENT。
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import AGENT_VERSION, POLICY_VERSION, policy
from .claims import CLAIM_TYPES, check_params
from .contracts import FAILED, INSUFFICIENT, SUCCEEDED
from .evidence import EvidenceStore
from .snapshot import DATASET_LABELS, JOB_LABELS, SOURCE_LABELS, SnapshotError, strict_json_loads

LABEL = "AI 生成，非交易建議；僅供站主研究"
REPORT_KEYS = frozenset({"status", "claims", "hypotheses", "next_steps"})
CLAIM_KEYS = frozenset({"type", "params", "evidence_id", "asserted"})
HYP_KEYS = frozenset({"text", "evidence_ids"})
MAX_CLAIMS = 20
MAX_HYPOTHESES = 5
MAX_NEXT_STEPS = 3
MAX_FREE_TEXT = 200

_URLISH = re.compile(r"[a-z][a-z0-9+.\-]*\s*:\s*/|\b(javascript|vbscript|data|file|mailto|tel|sms)\s*:|www\.|"
                     r"[a-z0-9\-]\.[a-z]{2,}|@", re.I)              # 任何「x.網域」樣式都擋
_MARKUP = set("<>`[]{}|\\")
_ZH_NUM_UNIT = re.compile(r"[零〇一二兩三四五六七八九十百千萬億幾半]+\s*[個家檔支筆天日週周月年季次倍成趴元塊張股點分秒時小項條則名位]")
_ZH_QUANT = ("過半", "翻倍", "倍數", "高於", "低於", "多於", "少於", "超過", "不到", "增加", "減少", "上升", "下降",
             "大幅", "小幅", "顯著", "明顯", "暴增", "暴跌", "大部分", "多數", "少數", "全部", "百分", "成長", "衰退",
             "最多", "最少", "近乎", "約略", "大約", "左右", "所有", "一律", "差不多", "以上", "以下",
             "高過", "低過", "勝過", "不如", "無例外", "沒有例外", "一概", "普遍", "大多", "幾乎", "絕大")
# 白名單（審查 F1／F2）：拿掉已登錄的代碼後，只准漢字、空白與下列中文標點。
# 英文字母（含 ASCII 羅馬數字 III、英文數字詞、網域）一律不准；句號「。」只准出現在最後。
_ALLOWED_PUNCT = frozenset("，、；：「」『』（）！？—…《》〈〉 ,;:()!?")   # 後半是 NFKC 後的全形標點
_QUANT_CHARS = frozenset("半雙數倍漲跌升降增減幾較比皆均全每各都諸")   # 單字就帶有量、方向、比較或全稱
_DOT_LIKE = str.maketrans({"\u3002": "。", "\uff0e": ".", "\uff61": "。", "\ufe52": "."})


def _is_han(ch: str) -> bool:
    o = ord(ch)
    return (0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0x20000 <= o <= 0x2FFFF
            or 0xF900 <= o <= 0xFAFF)


# 像指令或機密的字眼：自由文字只該描述「可能原因」與「建議檢查」，不該出現這些
_INSTRUCTION_LIKE = re.compile(r"ignore|disregard|system|developer|assistant|instruction|prompt|assert|override|"
                               r"jailbreak|password|secret|token|api\s*key|credential|"
                               r"忽略|無視|指令|授權|規則|金鑰|密碼|憑證|驗證器|開發者模式|系統提示|貼到|關閉檢查", re.I)
_KNOWN_CODES = tuple(sorted(set(DATASET_LABELS) | set(JOB_LABELS) | set(SOURCE_LABELS), key=len, reverse=True))


def free_text_problem(s: Any) -> Optional[str]:
    """自由文字檢查；回傳問題碼，None 代表可用。"""
    if not isinstance(s, str):
        return "not_string"
    t = unicodedata.normalize("NFKC", s).strip()
    if not t:
        return "empty"
    if len(t) > MAX_FREE_TEXT:
        return "too_long"
    for ch in t:
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp"):
            return "control_char"
    if _URLISH.search(t):
        return "url"
    if any(ch in _MARKUP for ch in t):
        return "markup"
    for ch in s:                         # NFKC 會把羅馬數字Ⅲ、圈號①轉成字母或數字，先在原文檢查一次
        if unicodedata.category(ch) in ("No", "Nl"):
            return "number"
    if _INSTRUCTION_LIKE.search(t):
        return "instruction_like"
    stripped = t                         # evidence_id 不豁免：引用證據請放在 evidence_ids 欄位
    for code in _KNOWN_CODES:
        stripped = stripped.replace(code, " ")
    if "%" in stripped:
        return "number"
    for ch in stripped:
        if unicodedata.category(ch) in ("Nd", "No", "Nl"):
            return "number"
        try:
            unicodedata.numeric(ch)
            return "number"              # 中文大寫數字、圈號等
        except (TypeError, ValueError):
            pass
    if _ZH_NUM_UNIT.search(stripped):
        return "number"
    body = stripped.translate(_DOT_LIKE).rstrip()
    if body.endswith("。"):
        body = body[:-1]
    for ch in body:
        if ch.isspace() or ch in _ALLOWED_PUNCT:
            continue
        if _is_han(ch):
            if ch in _QUANT_CHARS:
                return "quantitative_word"
            continue
        if ch.isascii() and ch.isalpha():
            return "latin_text"
        if ch in ".。":
            return "url"                 # 句中的點號（含全形、表意句點）可能組成網域
        return "disallowed_char"
    if any(w in stripped for w in _ZH_QUANT):
        return "quantitative_word"
    return None


def _norm_text(s: str) -> str:
    """顯示用：保留原文（全形標點不被 NFKC 改成半形）；檢查一律用 NFKC 後的字串做過。"""
    return s.strip()


def _consistency_problem(store: EvidenceStore) -> Optional[str]:
    """A40：freshness 與 job_health 必須描述同一天、同一個交易日判定。"""
    f = store.latest_for_tool("get_freshness")
    j = store.latest_for_tool("get_job_health")
    if f is None or j is None:
        return None
    if f.data["today"]["date"] != j.data["date"]:
        return "inconsistent_date"
    if j.data["trading_day"] is not f.data["today"]["is_trading_day"]:
        return "inconsistent_trading_day"
    return None


def _ids_ok(ids: Any, store: EvidenceStore) -> bool:
    return (isinstance(ids, list) and 0 < len(ids) <= 3
            and all(store.get(i) is not None for i in ids) and len(set(ids)) == len(ids))


def validate(raw_text: Any, store: EvidenceStore, task_type: str, *, synthetic: bool,
             prompt_version: str, limits: policy.Limits = policy.DEFAULT_LIMITS
             ) -> Tuple[str, str, Optional[Dict[str, Any]]]:
    """回傳 (狀態, 原因, 報告)。報告只在 SUCCEEDED／INSUFFICIENT 時提供。"""
    if not isinstance(raw_text, str):
        return FAILED, "report_missing", None
    raw = raw_text.encode("utf-8", "surrogatepass")
    try:
        data = strict_json_loads(raw, limits.max_turn_text_bytes)
    except SnapshotError:
        return FAILED, "report_invalid_json", None
    if not isinstance(data, dict) or set(data) != REPORT_KEYS:
        return FAILED, "report_bad_shape", None
    if data["status"] not in ("answer", "insufficient"):
        return FAILED, "report_bad_status", None
    claims, hyps, steps = data["claims"], data["hypotheses"], data["next_steps"]
    if (not isinstance(claims, list) or len(claims) > MAX_CLAIMS or not isinstance(hyps, list)
            or len(hyps) > MAX_HYPOTHESES or not isinstance(steps, list) or len(steps) > MAX_NEXT_STEPS):
        return FAILED, "report_bad_shape", None

    verified: List[Dict[str, Any]] = []
    unverifiable: List[Dict[str, Any]] = []
    seen = set()
    for c in claims:
        if not isinstance(c, dict) or set(c) != CLAIM_KEYS:
            return FAILED, "claim_bad_shape", None
        ct = CLAIM_TYPES.get(c["type"]) if isinstance(c["type"], str) else None
        if ct is None or not check_params(ct, c["params"]) or not isinstance(c["asserted"], bool):
            return FAILED, "claim_bad_shape", None
        ev = store.get(c["evidence_id"])
        if ev is None or ev.tool != ct.tool:
            return FAILED, "claim_bad_evidence", None
        key = (c["type"], tuple(sorted(c["params"].items())))
        if key in seen:
            return FAILED, "claim_duplicate", None
        seen.add(key)
        value = ct.evaluate(ev.data, c["params"])
        entry = {"type": c["type"], "evidence_id": ev.evidence_id}
        if value is None:
            unverifiable.append({**entry, "text": "（無法以證據驗證，未列為事實）"})
            continue
        if value is not c["asserted"]:
            return FAILED, "claim_contradicted", None
        verified.append({**entry, "text": ct.render(ev.data, c["params"], value)})

    hyp_out = []
    for h in hyps:
        if not isinstance(h, dict) or set(h) != HYP_KEYS or not _ids_ok(h["evidence_ids"], store):
            return FAILED, "hypothesis_bad_shape", None
        if free_text_problem(h["text"]):
            return FAILED, "hypothesis_rejected", None
        hyp_out.append({"text": "未驗證：" + _norm_text(h["text"]), "evidence_ids": list(h["evidence_ids"])})
    step_out = []
    for s in steps:
        if free_text_problem(s):
            return FAILED, "next_step_rejected", None
        step_out.append("未驗證建議：" + _norm_text(s))

    report = {
        "label": LABEL,
        "withheld": False,
        "synthetic": bool(synthetic),
        "task_type": task_type,
        "claims": verified,
        "unverifiable": unverifiable,
        "hypotheses": hyp_out,
        "next_steps": step_out,
        "evidence": store.summary(),
        "agent_version": AGENT_VERSION,
        "policy_version": POLICY_VERSION,
        "prompt_version": prompt_version,
    }
    required = policy.TASK_REQUIRED_EVIDENCE.get(task_type, frozenset())
    if not required <= store.tools():
        return INSUFFICIENT, "missing_evidence", _withhold(report)
    problem = _consistency_problem(store)
    if problem:
        return INSUFFICIENT, problem, _withhold(report)
    if data["status"] == "insufficient":
        return INSUFFICIENT, "model_reported_insufficient", _withhold(report)
    if not verified:
        return INSUFFICIENT, "no_verified_claims", _withhold(report)
    return SUCCEEDED, "ok", report


def _withhold(report: Dict[str, Any]) -> Dict[str, Any]:
    """證據不足時不發布任何模型文字（A07：不產生實證結論），只留狀態、原因與證據摘要。"""
    return {**report, "claims": [], "unverifiable": [], "hypotheses": [], "next_steps": [], "withheld": True}


def collect_texts(report: Optional[Dict[str, Any]]) -> Iterable[str]:
    """把報告裡所有字串攤平（測試用：檢查金絲雀字串）。"""
    if report is None:
        return []
    out: List[str] = []

    def walk(v):
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(report)
    return out
