"""股數／張數資料契約（2026-11-27，週報 P1-1）。

單一入口 resolve_shares()：內部一律以「整數股數」表示部位大小，依『資料 schema』判斷歷史欄位
suggested_lots 的單位，不依數值大小猜測。

schema（qty_unit_schema）：
  - "db_row_v1"  ：DB signals 表列。欄位名 suggested_lots，但歷史遺留實際存「股數」（TS-DATA-001）。
                    由 state_store.with_share_units() 在資料存取邊界標記。
  - "engine_v1"  ：signal_engine 產出的記憶體訊號 dict。suggested_lots＝張數（股數/1000），
                    suggested_shares＝股數。
  - 未標記        ：只有 suggested_shares 時可用（欄位名本身即單位）；只有 suggested_lots 時
                    單位未知 → fail closed（unknown_unit）。

回傳 QtyResult(shares, status, reason)：
  status ∈ ok｜zero｜missing｜invalid｜conflict｜unknown_unit
  只有 ok／zero 的 shares 可信；其餘 shares=None，呼叫端不得拿來新增風險（fail closed）。
"""
import math
from typing import NamedTuple, Optional

SCHEMA_DB_ROW = "db_row_v1"
SCHEMA_ENGINE = "engine_v1"
SHARES_PER_LOT = 1000
_TRUSTED = ("ok", "zero")


class QtyResult(NamedTuple):
    shares: Optional[int]
    status: str
    reason: str = ""

    @property
    def trusted(self) -> bool:
        return self.status in _TRUSTED


def _num(v):
    """轉成有限浮點數；None → None；無法轉換／NaN／inf／bool → 拋 ValueError。"""
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError(f"布林值不是數量：{v!r}")
    x = float(v)
    if not math.isfinite(x):
        raise ValueError(f"非有限值：{v!r}")
    return x


def _as_int_shares(x: float, what: str) -> int:
    if x < 0:
        raise ValueError(f"{what} 為負值：{x}")
    r = round(x)
    if abs(x - r) > 1e-6:
        raise ValueError(f"{what} 不是整數股：{x}")
    return int(r)


def resolve_shares(rec: dict, schema: Optional[str] = None) -> QtyResult:
    """由一筆訊號／持倉紀錄解析整數股數。schema 未給時讀 rec['qty_unit_schema']。"""
    if not isinstance(rec, dict):
        return QtyResult(None, "invalid", "紀錄不是 dict")
    schema = schema or rec.get("qty_unit_schema")
    if schema not in (None, SCHEMA_DB_ROW, SCHEMA_ENGINE):
        return QtyResult(None, "unknown_unit", f"未知的數量 schema：{schema!r}")
    try:
        s = _num(rec.get("suggested_shares"))
        lots = _num(rec.get("suggested_lots"))
    except (TypeError, ValueError) as e:
        return QtyResult(None, "invalid", str(e))

    implied = None                                   # 由歷史欄位依 schema 推得的股數
    try:
        if lots is not None:
            if schema == SCHEMA_DB_ROW:
                implied = _as_int_shares(lots, "suggested_lots（DB，股）")
            elif schema == SCHEMA_ENGINE:
                implied = _as_int_shares(lots * SHARES_PER_LOT, "suggested_lots（張→股）")
        shares = _as_int_shares(s, "suggested_shares") if s is not None else None
    except ValueError as e:
        return QtyResult(None, "invalid", str(e))

    if shares is not None:
        # engine 的 lots 只保留 3 位小數（=1 股精度），故容許 ±0.5 股
        if implied is not None and abs(implied - shares) > 0.5:
            return QtyResult(None, "conflict",
                             f"suggested_shares={shares} 與 suggested_lots 換算 {implied} 股不一致（schema={schema}）")
        return QtyResult(shares, "zero" if shares == 0 else "ok")
    if lots is None:
        return QtyResult(None, "missing", "suggested_shares 與 suggested_lots 皆缺")
    if implied is None:
        return QtyResult(None, "unknown_unit", "只有 suggested_lots 且未標示 schema，單位未知，不猜測")
    return QtyResult(implied, "zero" if implied == 0 else "ok")


def shares_or_raise(rec: dict, schema: Optional[str] = None, *, allow_zero: bool = True) -> int:
    """風控路徑用：無法可信解析即拋 ValueError（呼叫端走既有 fail-closed）。"""
    r = resolve_shares(rec, schema)
    if not r.trusted or (r.status == "zero" and not allow_zero):
        ident = rec.get("id") or rec.get("ticker") or rec.get("code") if isinstance(rec, dict) else None
        raise ValueError(f"部位數量無法解析［{ident}］：{r.status} {r.reason}".strip())
    return r.shares
