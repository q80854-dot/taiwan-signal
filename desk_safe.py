"""下單台三種方式各自的安全設定（2026-12-31 站主要求分開設定）。只有規則與檢查，不碰資料庫。

沒改過就用這裡的預設，偏嚴格；每一項都有能調的範圍，調不出範圍外。下面這些不開放調整、三種方式都一樣：
解鎖要 6 位數、閒置自動上鎖、換網路或裝置自動上鎖、半自動每一筆都要新的 6 位數、內容要簽章、全部停止隨時可按。
"""
import re

from trading_auth import Denied

DEFAULT = {
    "notify": {"detail": "full", "route": "first"},
    "semi": {"ticket": 120, "from": "", "to": "", "big": 0, "wrong": 3, "route": "first"},
    "auto": {"days": 7, "from": "08:30", "to": "13:25", "twice": 1, "bad": 2, "alert": 1, "route": "both"},
}
# 選項型：（可選的值）；數字型：（最小, 最大）
RULES = {
    "notify": {"detail": ("full", "brief"), "route": ("first", "both")},
    "semi": {"ticket": (30, 120), "big": (0, 200_000_000), "wrong": (1, 5), "route": ("first", "both")},
    "auto": {"days": (1, 7), "twice": (0, 1), "bad": (1, 5), "alert": (0, 1), "route": ("first", "both")},
}
NAMES = {"detail": "通知內容", "route": "通知管道", "ticket": "核對後幾秒內要送出", "from": "可以送單的時段", "to": "可以送單的時段", "big": "大額要兩組 6 位數", "wrong": "輸錯幾次就退回只提醒",
         "days": "授權天數", "twice": "開啟時要兩組 6 位數", "bad": "連續幾筆異常就停止", "alert": "通知送不到就暫停送單"}
FIELDS = tuple(f"{m}_{k}" for m, v in DEFAULT.items() for k in v)


def merged(v) -> dict:
    """存的內容加上預設：之後新增的項目，舊設定會自動補上預設值。"""
    v = v or {}
    return {m: {k: (v.get(m) or {}).get(k, d) for k, d in x.items()} for m, x in DEFAULT.items()}


def parse(raw: dict) -> dict:
    out = {}
    for m, base in DEFAULT.items():
        out[m] = {}
        for k in base:
            s = str(raw.get(f"{m}_{k}", "")).replace(",", "").strip()
            if k in ("from", "to"):
                if s and not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", s):
                    raise Denied("bad_safe", "時段請填 08:30 這種格式，不限就兩格都留白。", 400)
                out[m][k] = s
                continue
            rule = RULES[m][k]
            if isinstance(rule[0], str):
                if s not in rule:
                    raise Denied("bad_safe", f"「{NAMES[k]}」沒有這個選項。", 400)
                out[m][k] = s
            elif not re.fullmatch(r"[0-9]{1,10}", s) or not rule[0] <= int(s) <= rule[1]:
                raise Denied("bad_safe", f"「{NAMES[k]}」要填 {rule[0]:,} 到 {rule[1]:,}。", 400)
            else:
                out[m][k] = int(s)
        if "from" in base and (bool(out[m]["from"]) != bool(out[m]["to"]) or (out[m]["from"] and out[m]["from"] >= out[m]["to"])):
            raise Denied("bad_safe", "時段的開始要早於結束，不限就兩格都留白。", 400)
    if not out["auto"]["from"]:
        raise Denied("bad_safe", "全自動一定要有可以送單的時段。", 400)
    return out


def in_hours(v: dict, hm: str) -> bool:
    return not v.get("from") or v["from"] <= hm <= v["to"]
