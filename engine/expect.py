"""應有清單與完整性判定（純函式，不連線、不讀資料庫）。

不用「達到平常筆數的 90% 就算齊」：那會放過整批缺 5%，也會把停牌日誤判成缺漏。改成逐檔說明「誰該有、誰沒有、為什麼」。
status：
  complete    該有的都有
  gaps        資料到了，但有說不出原因的缺漏（逐檔列出）
  partial     結構上就不完整（筆數與官方宣告不符、代號不合理）
  provisional 已取得，但官方可能還會補（尚未通過隔天複查）
  collecting  申報期限還沒到
  unverified  缺少對照清單，無法判定（不當成齊）
"""
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Dict, Iterable, List, Optional, Set

from .parse import Parsed

RULE_VERSION = "1"
_DR = re.compile(r"^91\d{2,4}$")            # 台灣存託憑證：發行人依註冊地規定申報，不在本國月營收彙總表


@dataclass
class Verdict:
    status: str
    n_expected: Optional[int] = None
    missing: List[str] = field(default_factory=list)       # 說不出原因、而且是新出現的
    persistent: List[str] = field(default_factory=list)    # 說不出原因、前一次也缺（仍算缺漏，只是不必重複通知）
    explained: Dict[str, List[str]] = field(default_factory=dict)
    extra: List[str] = field(default_factory=list)         # 清單外多出來的代號
    notes: List[str] = field(default_factory=list)


@dataclass
class Company:
    code: str
    listed: Optional[str]         # YYYY-MM-DD；官方沒給時 None


def structural(p: Parsed) -> List[str]:
    out = []
    if p.declared is not None and p.declared != p.n_raw:
        out.append(f"官方宣告 {p.declared} 筆、實得 {p.n_raw} 筆")
    if p.dup:
        out.append(f"重複代號 {p.dup} 筆")
    return out


def judge_universe(p: Parsed, day: str, companies: Optional[Iterable[Company]], suspended: Optional[Set[str]],
                   prev_codes: Optional[Set[str]] = None, prev_missing: Optional[Set[str]] = None) -> Verdict:
    bad = structural(p)
    if bad:
        return Verdict("partial", notes=bad)
    companies = list(companies or [])
    if not companies:
        return Verdict("unverified", notes=["沒有公司清單可對照"])
    got = set(p.rows)
    not_yet = sorted(c.code for c in companies if c.listed and c.listed > day)
    exp = {c.code for c in companies} - set(not_yet)
    # 公司清單以外的（ETF、特別股、REIT…）沒有官方名冊可查，用「前一次有、這次沒有」抓突然消失的
    vanished = (set(prev_codes) - got - exp) if prev_codes else set()
    lack = (exp - got) | vanished
    sus = sorted(lack & (suspended or set()))
    lack -= set(sus)
    old = sorted(lack & (prev_missing or set()))
    new = sorted(lack - set(old))
    v = Verdict("gaps" if lack else "complete", len(exp), new, old,
                {k: x for k, x in (("停止交易", sus), ("尚未上市", sorted(set(not_yet) - got))) if x})
    if suspended is None:
        v.notes.append("沒有停止交易清單，停牌的會列為缺漏")
    return v


def judge_subset(p: Parsed, quote_codes: Optional[Set[str]], settled: bool) -> Verdict:
    """只列有交易的清單：缺某檔可能只是當天法人沒買賣，不能當成漏抓，只提供檔數參考。"""
    bad = structural(p)
    v = Verdict("partial" if bad else ("complete" if settled else "provisional"), notes=bad)
    if quote_codes:
        v.extra = sorted(set(p.rows) - quote_codes)
        v.explained = {"當日有行情、法人清單沒有（多為法人未交易，無法逐檔證實）": sorted(quote_codes - set(p.rows))}
        if v.extra:
            v.notes.append(f"{len(v.extra)} 檔不在同日行情內")
    else:
        v.notes.append("沒有同日行情可對照代號")
    if not settled and not bad:
        v.notes.append("尚未通過隔天複查")
    return v


def filing_deadline(period: str, is_trading: Callable[[date], bool]) -> date:
    """月營收申報期限：次月 10 日；遇非營業日順延。"""
    y, m = int(period[:4]), int(period[5:7])
    d = date(y + (m == 12), m % 12 + 1, 10)
    for _ in range(20):
        if is_trading(d):
            return d
        d += timedelta(days=1)
    return d


def judge_filing(p: Parsed, period: str, companies: Optional[Iterable[Company]], today: date, deadline: date) -> Verdict:
    bad = structural(p)
    if bad:
        return Verdict("partial", notes=bad)
    companies = list(companies or [])
    if not companies:
        return Verdict("unverified", notes=["沒有公司清單可對照"])
    y, m = int(period[:4]), int(period[5:7])
    end = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).isoformat()
    got = set(p.rows)
    late = {c.code for c in companies if c.listed and c.listed > end}
    dr = {c.code for c in companies if _DR.match(c.code)}
    exp = {c.code for c in companies} - late - dr
    lack = sorted(exp - got)
    v = Verdict("complete", len(exp), lack, [], {k: sorted(x - got) for k, x in (("當月底後才上市（櫃）", late), ("存託憑證", dr))
                                               if x - got}, sorted(got - {c.code for c in companies}))
    if today <= deadline:
        v.status = "collecting"
        v.notes.append(f"申報期限 {deadline.isoformat()} 前，尚未申報不算缺漏")
    elif lack:
        v.status = "gaps"
    return v
