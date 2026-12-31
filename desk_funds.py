"""下單金額的計算（2026-12-31 站主要求：依可支配金額量身計算，實際下單不超過設定）。只有計算，不碰資料庫、不送單。

金額一律用「分」的整數算，不用小數，避免進位誤差。買進成本含估計手續費，所以「不超過可支配金額」是連手續費一起算的。
手續費 0.1425%×折數，無條件進位到元，有最低金額；沒填就用多數券商的牌告（不打折、整張最低 20 元、零股最低 1 元）。
折扣是「月底退」的，下單當下仍要準備全額，所以額度照全額算。券商回報實際手續費後，帳上改用實際的。
"""
import re
from datetime import datetime

from config import COMMISSION_RATE, sell_tax_rate
from trading_auth import _TPE, Denied

LOT = 1000
MAX_QTY = 499 * LOT                          # 一筆委託最多 499 張
MODES = ("semi", "auto")
_BP = round(COMMISSION_RATE * 1_000_000)          # 每百萬分之幾：整數運算用
# 共用設定：（鍵, 名稱, 最小, 最大）。金額單位是元
SHARED = (("budget", "可支配金額", 1_000, 200_000_000), ("max_pos", "最多同時持有檔數", 1, 50), ("risk", "每筆最多虧損", 1, 50_000_000),
          ("day_loss", "每日虧損上限", 1, 50_000_000), ("slip", "賣出讓價百分比", 0, 9))
# 半自動、全自動各自的上限；0 代表不開放這種方式
EACH = (("per_order", "單筆金額", 0, 200_000_000), ("day_amount", "每日金額", 0, 200_000_000), ("day_count", "每日筆數", 0, 100))
FIELDS = tuple(k for k, *_ in SHARED) + tuple(f"{m}_{k}" for m in MODES for k, *_ in EACH) + ("lot", "scope", "fee_disc", "fee_min", "fee_odd", "fee_back")
MODE_NAME = {"semi": "半自動", "auto": "全自動"}


STD = (1000, 20, 1)                          # 手續費設定：（折數×100, 整張最低, 零股最低）。1000＝不打折


def plan_of(lim: dict, full: bool = False) -> tuple:
    """資金設定裡的手續費。月底才退的折扣，成交當下照全額（full=True 時一律不看折扣）。"""
    if not lim or "fee_disc" not in lim:
        return STD
    return (1000 if full or lim["fee_back"] == "later" else lim["fee_disc"], lim["fee_min"], lim["fee_odd"])


def fee(amt_c: int, qty: int, fp: tuple = STD) -> int:
    """估計手續費（分）：無條件進位到元，低於最低金額照最低算。"""
    if amt_c <= 0:
        return 0
    return max(fp[1] if qty >= LOT else fp[2], -(-amt_c * _BP * fp[0] // 100_000_000_000)) * 100


def tax(amt_c: int, code: str, on: str = "") -> int:
    """賣出證交稅（分），無條件進位到元。on：成交日，沒給就用今天（債券 ETF 停徵期間內不課稅，見 config.sell_tax_rate）。"""
    return -(-amt_c * round(sell_tax_rate(code, on or datetime.now(_TPE).strftime("%Y-%m-%d")) * 10_000) // 1_000_000) * 100


def cost(qty: int, price_c: int, fp: tuple = STD) -> int:
    """買進要準備的錢（分），含估計手續費。"""
    return qty * price_c + fee(qty * price_c, qty, fp)


def net(qty: int, price_c: int, code: str, fp: tuple = STD) -> int:
    """賣出實拿的錢（分），扣掉估計手續費與證交稅。"""
    amt = qty * price_c
    return amt - fee(amt, qty, fp) - tax(amt, code)


def tick(price_c: int, code: str) -> int:
    """升降單位（分）。ETF、ETN、受益證券（代號 00～02 開頭）50 元以下 0.01、以上 0.05；股票六級距。"""
    if re.match(r"0[0-2]", code):
        return 1 if price_c < 5_000 else 5
    for top, t in ((1_000, 1), (5_000, 5), (10_000, 10), (50_000, 50), (100_000, 100)):
        if price_c < top:
            return t
    return 500


def align(price_c: int, code: str, up: bool = False) -> int:
    """對齊升降單位：買進往下（不會比原價貴），賣出讓價也往下。"""
    t = tick(price_c, code)
    return -(-price_c // t) * t if up else price_c // t * t


def loss_at(qty: int, price_c: int, stop_c: int, code: str, fp: tuple = STD) -> int:
    """在停損價賣出時的虧損（分），含買賣手續費與證交稅。"""
    return cost(qty, price_c, fp) - net(qty, stop_c, code, fp)


def reach(qty: int, cost_c: int, gain_c: int, code: str, fp: tuple = STD) -> int:
    """賣在哪個價位（分，對齊升降單位）才實拿 cost_c＋gain_c；gain_c=0 就是損益兩平價。"""
    lo, hi = 1, (cost_c + gain_c) // qty * 2 + 10_000
    while lo < hi:
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if net(qty, mid, code, fp) >= cost_c + gain_c else (mid + 1, hi)
    p = align(lo, code, True)
    while net(qty, p, code, fp) < cost_c + gain_c:       # 手續費進位會讓實拿金額偶爾倒退一元
        p += tick(p, code)
    best, q = p, p
    for _ in range(60):                                  # 同樣因為進位，更低的價位可能已經夠了；往下找一小段，取最低的
        q = align(q - 1, code) if q > 1 else 0
        if q <= 0:
            break
        if net(qty, q, code, fp) >= cost_c + gain_c:
            best = q
    return best


def band(ref_c: int, code: str):
    """一般股票的漲停、跌停（分）：參考價 ±10%，漲停往下、跌停往上對齊升降單位。ETF 等規則不同的回 None。"""
    if not re.fullmatch(r"[1-9][0-9]{3}", code) or ref_c <= 0:
        return None
    return align(ref_c * 110 // 100, code), align(-(-ref_c * 90 // 100), code, True)


def _top(ok, lot: str) -> int:
    """符合條件的最大股數（條件隨股數只會越來越緊）。先看能買幾張；一張都不行、又允許零股，才看 1～999 股。整張和零股不能合成一筆。"""
    def most(unit, hi):
        lo = 0
        while lo < hi:
            mid = (lo + hi + 1) // 2
            lo, hi = (mid, hi) if ok(mid * unit) else (lo, mid - 1)
        return lo * unit
    return most(LOT, MAX_QTY // LOT) or (most(1, LOT - 1) if lot == "odd" else 0)


def size(code: str, price_c: int, stop_c: int, caps, risk_c: int, lot: str, fp: tuple = STD) -> dict:
    """依金額算股數。caps：[(名稱, 可用金額（分）)]，取最緊的一項；另外碰到停損時的虧損（含費用）不超過 risk_c。
    回 {qty, cost, loss, by（哪一項決定的）, why（算出 0 股的原因）}。"""
    if not 0 < stop_c < price_c:
        return {"qty": 0, "cost": 0, "loss": 0, "by": "", "why": "這筆訊號沒有可用的停損價，不計算股數"}
    by, cash = min(caps, key=lambda x: x[1])
    q = _top(lambda n: cost(n, price_c, fp) <= cash, lot)
    r = _top(lambda n: loss_at(n, price_c, stop_c, code, fp) <= risk_c, lot)
    if r < q:
        q, by = r, "每筆最多虧損"
    if not q:
        n, name = (1, "一股") if lot == "odd" else (LOT, "一張")
        need = f"含費用的停損虧損要 {-(-loss_at(n, price_c, stop_c, code, fp) // 100):,} 元" if by == "每筆最多虧損" else f"含手續費要 {-(-cost(n, price_c, fp) // 100):,} 元"
        return {"qty": 0, "cost": 0, "loss": 0, "by": by, "why": f"受「{by}」限制，不夠買{name}（{need}）"}
    return {"qty": q, "cost": cost(q, price_c, fp), "loss": loss_at(q, price_c, stop_c, code, fp), "by": by, "why": ""}


def parse(raw: dict) -> dict:
    """把畫面填的內容變成設定；任何一格不對就丟 Denied，不猜、不補預設。"""
    def num(key, name, lo, hi):
        s = str(raw.get(key, "")).replace(",", "").strip()
        if not re.fullmatch(r"[0-9]{1,12}", s) or not lo <= int(s) <= hi:
            raise Denied("bad_limit", f"「{name}」要填 {lo:,} 到 {hi:,} 的整數。", 400)
        return int(s)
    out = {k: num(k, n, lo, hi) for k, n, lo, hi in SHARED}
    for m in MODES:
        v = {k: num(f"{m}_{k}", MODE_NAME[m] + n, lo, hi) for k, n, lo, hi in EACH}
        if any(v.values()) and not all(v.values()):
            raise Denied("bad_limit", f"{MODE_NAME[m]}的三個數字要全部填；不開放就全部填 0。", 400)
        if v["per_order"] > v["day_amount"]:
            raise Denied("bad_limit", f"{MODE_NAME[m]}的單筆金額不能大於每日金額。", 400)
        if v["day_amount"] > out["budget"]:
            raise Denied("bad_limit", f"{MODE_NAME[m]}的每日金額不能大於可支配金額。", 400)
        out[m] = v
    if out["risk"] > out["budget"] or out["day_loss"] > out["budget"]:
        raise Denied("bad_limit", "虧損上限不能大於可支配金額。", 400)
    out["lot"], out["scope"] = str(raw.get("lot") or ""), str(raw.get("scope") or "")
    if out["lot"] not in ("whole", "odd") or out["scope"] not in ("list", "signals"):
        raise Denied("bad_limit", "請選擇要不要買零股，以及哪些股票可以買。", 400)
    codes = sorted({c.upper() for c in re.split(r"[\s,，、]+", str(raw.get("codes") or "")) if c})
    if len(codes) > 200 or any(not re.fullmatch(r"[0-9]{4,6}[A-Z]?", c) for c in codes):
        raise Denied("bad_codes", "可交易名單要填股票代號，用空白或逗號分開，最多 200 檔。", 400)
    if out["scope"] == "list" and not codes:
        raise Denied("bad_codes", "選「只買名單內」時，名單至少要有一檔。", 400)
    out["codes"] = codes
    disc = str(raw.get("fee_disc") or "10").strip()
    if not re.fullmatch(r"[0-9]{1,2}(\.[0-9]{1,2})?", disc) or not 0 < round(float(disc) * 100) <= 1000:
        raise Denied("bad_limit", "「手續費折數」填 10 以下的數字，例如 2.8；不打折填 10。", 400)
    out["fee_disc"] = round(float(disc) * 100)
    for k, name, dft in (("fee_min", "整張最低手續費", STD[1]), ("fee_odd", "零股最低手續費", STD[2])):
        out[k] = num(k, name, 0, 1000) if str(raw.get(k) or "").strip() else dft
    out["fee_back"] = "later" if raw.get("fee_back") == "later" else "now"
    return out
