"""不同產業看不同的數字（2026-12-28 站主：「金融股就不太適合用一般的現金流、營收來看」）。

官方財報本來就依業別分成六種報表（一般 ci、銀行 basi、金控 fh、保險 ins、證券期貨 bd、異業 mim），這裡照報表種類決定：
  focus      這類公司先看哪幾個數字、哪些數字不適用、為什麼
  structure  金融業的損益結構（利息收益、其他收益、呆帳提存、保險準備、營業費用），取代「毛利率、營業利益率」
只供畫面顯示：不進評分、不進掃描；策略、fund_score、v5Score 都不讀這裡。
金額全部來自官方報表的同一列；各科目加總對不上官方的稅前損益就整塊不給（不猜、不補）。純函式不連線。
"""
import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

FIN_KINDS = ("fh", "basi", "ins", "bd")

# 每種類型：名稱、先看哪些（鍵由前端對應到數字）、哪些不適用、一句說明
_FIN = {
    "fh": ("金控", ["eps", "roe", "bvps", "pb", "oci", "provision"],
           "金控的收益包含利息、手續費、保險與投資損益，每月「營收」會跟著股債市大幅波動，沒有毛利；負債多半是存款與保單，負債比高是正常的。所以看獲利、股東權益報酬率與每股淨值。"),
    "basi": ("銀行", ["eps", "roe", "bvps", "pb", "cost_income", "provision"],
             "銀行賺的是利差與手續費，沒有毛利；存款算負債，負債比高是正常的。所以看股東權益報酬率、費用率與呆帳提存。"),
    "ins": ("保險", ["eps", "roe", "bvps", "pb", "oci"],
            "保險業 2026 年起改用新的保險合約會計（IFRS 17），報表上的營業收入和過去的保費收入不能相比，毛利率、營收年增都不適用。所以看獲利、股東權益報酬率與每股淨值。"),
    "bd": ("證券期貨", ["eps", "roe", "bvps", "pb", "op_margin"],
           "證券期貨業的收益跟著市場成交量與自營投資損益變動，沒有毛利；客戶款項算負債，負債比高是正常的。所以看獲利、股東權益報酬率與每股淨值。"),
}
_NA_FIN = ["gross_margin", "revenue_yoy", "debt_ratio", "cash_flow"]

# 一般產業：只在讀法真的不同時才另外寫；其餘用 _GENERAL
_SECTOR = {
    "建材營造": (["rev_ttm", "rev_cum_yoy", "eps", "roe", "debt_ratio", "current_ratio"], ["revenue_mom"],
             "建設公司在完工交屋時才認列營收，單月可能差好幾倍；看近 12 個月合計與累計，比看單月年增準。"),
    "航運業": (["revenue_yoy", "op_margin", "eps", "roe", "debt_ratio"], [],
            "航運獲利主要受運價與油價影響，營業利益率起伏大；本益比在獲利高峰時會看起來很低，不宜單獨拿來判斷。"),
    "生技醫療業": (["rev_ttm", "op_margin", "eps", "current_ratio", "bvps"], [],
              "研發中的公司可能長期虧損，本益比不適用；先看虧損大小、流動資產夠不夠還短期負債，以及每股淨值。"),
    "電子通路業": (["revenue_yoy", "op_margin", "roe", "current_ratio", "eps"], [],
              "通路業毛利率本來就低，靠週轉賺錢；看營業利益率與股東權益報酬率，不宜拿毛利率和製造業相比。"),
    "貿易百貨": (["revenue_yoy", "gross_margin", "op_margin", "roe", "eps"], [],
             "零售百貨有明顯的旺季（年節、週年慶），營收要和去年同月比，不宜和上個月比。"),
    "油電燃氣業": (["yield", "eps", "roe", "debt_ratio", "op_margin"], [],
              "公用事業受管制、成長慢；多半看股利穩不穩定、股東權益報酬率與負債。"),
    "半導體業": (["revenue_yoy", "gross_margin", "op_margin", "roe", "eps"], [],
             "半導體有明顯的景氣循環，毛利率的升降通常比營收更早反映產能利用率與報價。"),
}
_GENERAL = (["revenue_yoy", "gross_margin", "op_margin", "roe", "eps", "debt_ratio"], [], None)
_MIM = (["rev_ttm", "eps", "roe", "bvps", "debt_ratio"], ["gross_margin", "op_margin"],
        "這家公司的官方財報用「異業」格式（本業跨不同行業），沒有列毛利與營業利益。")


def focus(kind: Optional[str], sector: Optional[str]) -> Dict:
    """這檔先看哪幾個數字。kind＝官方報表種類（最優先，和公司實際申報的格式一致）；sector＝官方產業別。"""
    if kind in _FIN:
        name, keys, why = _FIN[kind]
        return {"type": kind, "name": name, "keys": keys, "na": list(_NA_FIN), "why": why, "financial": True}
    if kind == "mim":
        keys, na, why = _MIM
        return {"type": "mim", "name": sector or "異業", "keys": keys, "na": na, "why": why, "financial": False}
    keys, na, why = _SECTOR.get(sector or "", _GENERAL)
    return {"type": "ci", "name": sector or "一般產業", "keys": keys, "na": na, "why": why, "financial": False}


def _num(v) -> Optional[float]:
    try:
        s = str(v).replace(",", "").strip()
        f = float(s) if s else None
        return f if f is not None and f == f else None
    except (TypeError, ValueError):
        return None


def _close(a, b) -> bool:
    return a is not None and b is not None and abs(a - b) <= max(2.0, abs(b) * 0.002)


def parts(kind: str, r: Dict) -> Optional[Dict]:
    """官方一列 → 金融業的損益科目（千元）。空白科目＝該公司沒有這一項（當 0 參與加總、顯示時不列）。
    加總對不上官方稅前損益 → None。"""
    g = lambda k: _num(r.get(k))
    z = lambda v: 0.0 if v is None else v
    if kind == "fh":
        from fundamentals import fh_income_fields
        f = fh_income_fields(r)                        # 官方金控表欄名錯位一格，由帳務恆等式判斷是哪一種排法
        if not f:
            return None
        if f["layout"] == "shifted":
            p = {"interest": g("利息淨收益"), "other": g("其他收益及費損淨額"), "total": g("利息以外淨收益"), "provision": g("淨收益"),
                 "ins_reserve": g("呆帳費用、承諾及保證責任準備提存"), "opex": g("保險負債準備淨變動"), "pretax": g("營業費用")}
        else:
            p = {"interest": g("利息淨收益"), "other": g("利息以外淨收益"), "total": g("淨收益"), "provision": g("呆帳費用、承諾及保證責任準備提存"),
                 "ins_reserve": g("保險負債準備淨變動"), "opex": g("營業費用"), "pretax": g("繼續營業單位稅前損益")}
    elif kind == "basi":
        a, b = g("利息淨收益"), g("利息以外淨損益")
        p = {"interest": a, "other": b, "total": a + b if a is not None and b is not None else None,
             "provision": g("呆帳費用、承諾及保證責任準備提存"), "ins_reserve": None, "opex": g("營業費用"), "pretax": g("繼續營業單位稅前淨利（淨損）")}
    else:
        return None
    if p["total"] is None or p["pretax"] is None or not _close(p["interest"] + p["other"], p["total"]) \
            or not _close(p["total"] - z(p["provision"]) - z(p["ins_reserve"]) - z(p["opex"]), p["pretax"]):
        return None
    return p


def oci(r: Dict) -> Optional[float]:
    """本期其他綜合損益（稅後，千元）：股票、債券評價變動等，不進每股盈餘，但會直接增減淨值。各業別欄名不同。"""
    for k in ("本期其他綜合損益（稅後淨額）", "其他綜合損益（稅後）", "其他綜合損益（淨額）", "其他綜合損益"):
        v = _num(r.get(k))
        if v is not None:
            return v
    return None


def structure(kind: Optional[str], r: Optional[Dict], equity_parent: Optional[float] = None) -> Optional[Dict]:
    """金融業的損益結構與比率（期間＝該列的今年累計，不換算成一年）。金額千元，比率 %。"""
    if kind not in FIN_KINDS or not r:
        return None
    p = parts(kind, r) if kind in ("fh", "basi") else None
    o = oci(r)
    if kind in ("fh", "basi") and not p and o is None:
        return None
    pct = lambda a, b: round(a / b * 100, 1) if a is not None and b is not None and b > 0 else None
    out = {"kind": kind, "parts": p, "oci": o, "oci_equity": pct(o, equity_parent)}
    if p:
        # 收益合計為正、兩個來源都不是負數時，占比才有意義
        ok = p["total"] > 0 and p["interest"] >= 0 and p["other"] >= 0
        out.update(interest_share=pct(p["interest"], p["total"]) if ok else None,
                   cost_income=pct(p["opex"], p["total"]), provision_share=pct(p["provision"], p["total"]))
    return out


def current(code: str, sector: Optional[str]) -> Dict:
    """單檔：focus＋structure。官方財報快取裡沒有這檔時只給 focus（依產業別）。"""
    import official_pack as op
    inc = (op._cache.get("income") or {}).get("data") or {}
    bal = (op._cache.get("balance") or {}).get("data") or {}
    r, b = inc.get(code), bal.get(code) or {}
    kind = (r or {}).get("_kind")
    if kind is None and sector and "金融" in sector:      # 財報還沒讀到：先不套一般產業的看法
        return {"focus": None, "structure": None}
    same = r and (str(r.get("季別") or r.get("Season")), str(r.get("年度") or r.get("Year"))) == (str(b.get("季別")), str(b.get("年度")))
    eq = next((v for v in (_num(b.get(k)) for k in ("歸屬於母公司業主之權益合計", "歸屬於母公司業主之權益")) if v is not None), None) if same else None
    st = structure(kind, r, eq)
    if st:
        y = str(r.get("年度") or r.get("Year") or "").strip()
        st["period"] = f"{int(y) + 1911}Q{str(r.get('季別') or r.get('Season')).strip()}" if y.isdigit() else None
    return {"focus": focus(kind, sector), "structure": st}
