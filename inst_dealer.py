"""自營商買賣超（張）的唯一算法（OPS-1227-DATA-QUALITY）。只用在顯示，不影響選股、評分與風控。

口徑：自營商（含外資自營商）＝三大法人合計 − 外資 − 投信，用「股數」相減後才換算成張。
原本買賣超排行用股數相減，個股頁、累計榜、類股用各自四捨五入後的張數相減，同一檔可能差 1 張。
資料庫 inst_daily.dealer_net 存股數換算的結果；加欄位以前寫入的日子沒有這個值（NULL），
只能用已進位的張數相減，最多差 1 張——derived() 可以判斷是不是這種推算值。
"""
from typing import Dict, Optional

# 逐列與加總共用的 SQL 寫法（SQLite、Postgres 相同）
SQL = "COALESCE(dealer_net, total_net - foreign_net - trust_net)"
SQL_NO_COL = "total_net - foreign_net - trust_net"      # 加欄位失敗時的退路（state_store._inst_dealer_col）


def from_shares(total, foreign, trust) -> Optional[int]:
    """股數 → 自營商張數（先相減、後換算；半張往遠離 0 進位）。任一缺值回 None，不補 0。"""
    if None in (total, foreign, trust):
        return None
    s = total - foreign - trust
    return int((abs(s) + 500) // 1000) * (1 if s >= 0 else -1)


def of(row: Dict) -> Optional[int]:
    """inst_daily 的一列（張）→ 自營商張數。有存就用存的，沒有才用張數相減；缺值回 None。"""
    d = row.get("dealer_net")
    if d is not None:
        return int(d)
    v = [row.get(k) for k in ("total_net", "foreign_net", "trust_net")]
    return None if None in v else int(v[0] - v[1] - v[2])


def derived(row: Dict) -> bool:
    """這一列的自營商是不是由已進位的張數推算（最多差 1 張）。"""
    return row.get("dealer_net") is None and of(row) is not None
