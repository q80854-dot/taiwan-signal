"""美國總經數值的原始發布機關（2026-12-29；12/31 起先問這裡，拿不到才問聯準銀行 FRED）。

  普查局            零售銷售、耐久財新訂單、新屋開工、營建許可、新屋銷售、貿易收支（各調查的整批下載檔，季調）
  聯準會 G.17       工業生產指數（季調）
  勞工部            每週初領、續領失業金（季調）：官方資料介面，要站主在 Render 設 DOL_API_KEY（免費註冊）；沒設就只能問 FRED
FRED 的數列就是從這些機關轉錄；月增率同樣用公布的水準值換算。普查局與聯準會是公開檔案，不需要金鑰。
勞工部介面的欄位依官方說明頁（dataportal.dol.gov/datasets/10305，12/31 查）：rptdate＝當週結束日，c5＝季調初領、c7＝季調續領，單位人；
官方註明比新聞稿晚至少 30 分鐘。金鑰只能放在網址參數，錯誤訊息一律不帶網址。
只在 calendar_macro 的排程裡用；抓不到就丟例外，不補值。只供顯示。
"""
import csv
import io
import json
import os
import re
import zipfile
from datetime import date, timedelta
from typing import Dict, Tuple

URL_CENSUS = "https://www.census.gov/econ_getzippedfile/?programCode={c}"
URL_DOL = "https://apiprod.dol.gov/v4/get/ETA/ui_national_weekly_claims/json"
URL_G17 = "https://www.federalreserve.gov/releases/g17/Current/ipdisk/ip_sa.txt"
_MON = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
KEEP_FROM = 6                                         # 只留最近幾年，月增率與畫面都夠用

_C = ("美國普查局", "https://www.census.gov/economic-indicators/")
_F = ("美國聯準會 G.17", "https://www.federalreserve.gov/releases/g17/current/")
_D = ("美國勞工部", "https://dataportal.dol.gov/datasets/10305")
# FRED 數列 → (出處, 檔案, 類別代號, 資料代號)
DIRECT: Dict[str, Tuple] = {
    "ICSA": (_D, "dol", "c5", None), "CCSA": (_D, "dol", "c7", None),
    "INDPRO": (_F, "g17", "B50001", None),
    "RSAFS": (_C, "MARTS", "44X72", "SM"), "DGORDER": (_C, "M3ADV", "MDM", "NO"), "HOUST": (_C, "RESCONST", "ASTARTS", "TOTAL"),
    "PERMIT": (_C, "RESCONST", "APERMITS", "TOTAL"), "HSN1F": (_C, "RESSALES", "ASOLD", "TOTAL"), "BOPGSTB": (_C, "FTD", "BOPGS", "BAL")}


def _err(s: str):
    from calendar_store import SourceError
    return SourceError(s)


def _num(v):
    from calendar_macro import _num as f
    return f(v)


def parse_census(raw: bytes) -> Dict[Tuple[str, str], Dict[str, float]]:
    """普查局整批檔（ZIP 內一個 CSV，前半是代號表、DATA 之後是數值）→ {(類別, 資料): {月份: 全國季調值}}。"""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        info = next((i for i in z.infolist() if i.filename.lower().endswith(".csv")), None)
        if info is None or info.file_size > 40_000_000:
            raise _err("普查局檔案格式不符")
        text = z.read(info).decode("utf-8-sig", "replace")
    maps, sec, head, out = {}, "", None, {}
    for r in csv.reader(io.StringIO(text)):
        r = [x.strip() for x in r]
        if not any(r):
            continue
        if len(r) == 1 and r[0].isupper():
            sec, head = r[0], None
        elif sec in ("CATEGORIES", "DATA TYPES", "GEO LEVELS", "TIME PERIODS", "DATA"):
            if head is None:
                head = r
                if sec == "DATA" and not {"per_idx", "cat_idx", "dt_idx", "geo_idx", "is_adj", "val"} <= set(head):
                    raise _err("普查局欄位改了")
            elif sec != "DATA":
                maps.setdefault(sec, {})[r[0]] = r[1]
            else:
                d = dict(zip(head, r))
                if d["is_adj"] != "1" or d.get("et_idx", "0") != "0" or maps["GEO LEVELS"].get(d["geo_idx"]) != "US":
                    continue
                m, v = re.fullmatch(r"([A-Z][a-z]{2})-(\d{4})", maps["TIME PERIODS"].get(d["per_idx"], "")), _num(d["val"])
                if m and v is not None and int(m[2]) >= date.today().year - KEEP_FROM:
                    k = (maps["CATEGORIES"].get(d["cat_idx"]), maps["DATA TYPES"].get(d["dt_idx"]))
                    out.setdefault(k, {})[f"{m[2]}-{_MON[m[1]]:02d}"] = v
    if not out:
        raise _err("普查局檔案沒有數值")
    return out


def parse_g17(raw: bytes, code: str) -> Dict[str, float]:
    out = {}
    for ln in raw.decode("ascii", "replace").splitlines():
        m = re.match(rf'"{code}"\s+(\d{{4}})\s+(.+)', ln)
        if m and int(m[1]) >= date.today().year - KEEP_FROM:
            for i, x in enumerate(m[2].split()[:12]):
                v = _num(x)
                if v is not None:
                    out[f"{m[1]}-{i + 1:02d}"] = v
    if not out:
        raise _err("G.17 格式不符")
    return out


def dol_key() -> str:
    return (os.environ.get("DOL_API_KEY") or "").strip()


def ready(sid: str) -> bool:
    """這個數列現在能不能向原始機關要（失業金要先設金鑰）。"""
    return sid in DIRECT and (DIRECT[sid][1] != "dol" or bool(dol_key()))


def parse_dol(raw: bytes) -> Dict[str, Dict[str, float]]:
    """勞工部每週失業金 → {欄位: {當週結束日: 人數}}。同一週出現兩個不同的數字、日期不是週六、人數不合理，都當成格式變了。"""
    j = json.loads(raw)
    rows = j.get("data") if isinstance(j, dict) else j
    out: Dict[str, Dict[str, float]] = {"c5": {}, "c7": {}}
    for r in rows if isinstance(rows, list) else []:
        d = str(r.get("rptdate") or "")[:10] if isinstance(r, dict) else ""
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", d):
            continue
        for c, (lo, hi) in (("c5", (50_000, 20_000_000)), ("c7", (300_000, 60_000_000))):
            v = _num(r.get(c))
            if not v:                                     # 續領比初領晚一週：還沒有的那一格是空的或 0
                continue
            if date.fromisoformat(d).weekday() != 5 or not lo <= v <= hi or out[c].get(d, v) != v:
                raise _err("勞工部資料格式不符")
            out[c][d] = v
    if len(out["c5"]) < 4 or len(out["c7"]) < 4:
        raise _err("勞工部資料筆數不足")
    return out


def levels(sid: str, files: Dict) -> Dict[str, float]:
    """某個 FRED 數列的水準值，直接取自原始機關。files：這一輪已抓的檔案（同一個檔有兩個數列，只抓一次；失敗也不再抓第二次）。"""
    import calendar_macro as cm
    if sid not in DIRECT:
        raise _err("沒有備援")
    _who, f, a, b = DIRECT[sid]
    if f not in files:
        try:
            if f == "dol" and not dol_key():
                raise _err("尚未設定勞工部金鑰")
            files[f] = (cm._get(URL_G17, 6_000_000, (8, 40)) if f == "g17"
                        else parse_dol(cm._get(URL_DOL, 300_000, (8, 25), params={"X-API-KEY": dol_key(), "limit": 60, "sort": "desc", "sort_by": "rptdate"})) if f == "dol"
                        else parse_census(cm._get(URL_CENSUS.format(c=f), 6_000_000, (8, 40))))
        except Exception as e:
            files[f] = e
    got = files[f]
    if isinstance(got, Exception):
        raise got
    if f == "g17":
        return parse_g17(got, a)
    if f == "dol":
        return got[a]
    if (a, b) not in got:
        raise _err(f"普查局 {f} 沒有 {a}")
    return got[(a, b)]


def fresh_enough(p: str, today: date) -> bool:
    """最新一期不能太舊（月資料月初起 130 天內、週資料 25 天內），免得對方檔案停更時拿舊值來換。"""
    if len(p) == 10:
        return timedelta(0) <= today - date.fromisoformat(p) <= timedelta(days=25)
    return today - date.fromisoformat(p + "-01") <= timedelta(days=130)
