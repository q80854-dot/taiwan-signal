"""2026-12-27 資安觀察規則與固定上限（站主核准後才能改）。

這裡只放常數與純函式，執行期只讀：學習、統計、週報都不能改這裡的任何值。要改＝改程式＝走 PR，
而且 EXPECTED_HASH 要一起換；tests/test_security_rules_1227.py 會擋下沒有一起換的變動（同策略凍結的做法）。

規則用來累計分數、寫紀錄、給站主看。預設不會封鎖任何人；站主開啟自動阻擋時，達到「高」的來源才會暫時被擋（security_block）。
"""
import hashlib
import json
import re
from typing import Dict, Iterable, Tuple

WINDOW = 600                 # 同一來源看最近 10 分鐘

# 每條規則：分數、10 分鐘內最多累計幾分、名稱、已知的正常情況（給站主判斷是不是誤報）
RULES: Dict[str, Dict] = {
    "R1": {"ver": 1, "points": 5, "cap": 25, "name": "開啟本站沒有的常見探測網址", "fp": "幾乎沒有，本站沒有這些網址"},
    "R2": {"ver": 1, "points": 2, "cap": 20, "name": "呼叫不存在的資料端點", "fp": "很久沒重新整理的舊分頁"},
    "R3": {"ver": 1, "points": 1, "cap": 6, "name": "沒登入就呼叫站主端點（只數不同的端點）", "fp": "站主登入過期、頁面還開著"},
    "R4": {"ver": 1, "points": 4, "cap": 4, "name": "登入憑證的簽章不正確", "fp": "剛更換過登入金鑰"},
    "R5": {"ver": 1, "points": 3, "cap": 12, "name": "寫入要求缺少必要標頭或來自別的網站", "fp": "瀏覽器外掛"},
    "R6": {"ver": 1, "points": 1, "cap": 8, "name": "參數格式不正確", "fp": "手動改網址"},
    "R7": {"ver": 1, "points": 1, "cap": 5, "name": "超過請求次數上限", "fp": "同時開很多分頁"},
    "R8": {"ver": 1, "points": 2, "cap": 6, "name": "登入沒有完成", "fp": "在 Google 畫面按了取消"},
}
# 分數達到多少列入哪一級。「要留意」只寫紀錄；「高」在站主開啟自動阻擋時會暫時擋下。
LEVELS = {"notice": 10, "high": 20}
HIGH_MIN_RULES = 2           # 「高」還要命中兩種以上規則，或 R1 四次以上
HIGH_MIN_PROBES = 4
LEVEL_NAMES = {"notice": "要留意", "high": "高"}

# 現有防護的固定值：每日自我檢查會拿實際生效的值來比，不一樣就通知站主
HARD = {"RATE_LIMIT": 240, "HEAVY_LIMIT": 40, "BAN_DENIES": 40, "BAN_WINDOW": 300, "BAN_SECS": 900,
        "STRICT_RATE": 120, "STRICT_HEAVY": 15, "STRICT_BAN_DENIES": 15, "STRICT_BAN_SECS": 3600,
        "PER_IP_MAX": 5, "GLOBAL_MAX": 30}

# 不用登入就能讀的資料端點（其餘 GET 都要先登入）；closed＝由端點自己驗證
PUBLIC_GET = frozenset({"/api/me", "/api/public/heartbeat", "/api/public/pulse", "/api/public/summary",
                        "/api/public/research-snapshots", "/api/public/research-snapshots/<int:snap_id>"})
PUBLIC_WRITE = frozenset({"/api/public/challenger/upload"})

# 平常值的學習：同類時段（交易日／休市日 × 幾點）取中位數與中位差
LEARN = {"min_samples": 10, "max_samples": 20, "days": 70, "delay_h": 24, "k": 6.0, "floor": {"n": 600, "bad": 60},
         "week_up": 1.2, "max_up": 3.0, "per_source": 600}

_PROBE = re.compile(r"(?:^|/)(?:\.env|\.git|wp-[a-z]+|phpmyadmin|cgi-bin)(?:[/.]|$)|/vendor/phpunit|\.php$", re.I)


def is_probe(path: str) -> bool:
    return bool(_PROBE.search((path or "")[:300]))


def score(hits: Iterable[Tuple[str, int]]) -> Tuple[int, Dict[str, int]]:
    """hits＝(規則, 次數)；回傳（總分, 各規則得分）。每條規則各自封頂。"""
    by: Dict[str, int] = {}
    for rule, n in hits:
        r = RULES.get(rule)
        if r and n > 0:
            by[rule] = min(r["cap"], by.get(rule, 0) + r["points"] * int(n))
    return sum(by.values()), by


def level(total: int, by: Dict[str, int]) -> str:
    """"" ／ notice ／ high。單一規則（R1 除外）不會到 high。"""
    if total >= LEVELS["high"] and (len(by) >= HIGH_MIN_RULES or by.get("R1", 0) >= HIGH_MIN_PROBES * RULES["R1"]["points"]):
        return "high"
    return "notice" if total >= LEVELS["notice"] else ""


def rules_hash() -> str:
    body = {"window": WINDOW, "rules": RULES, "levels": LEVELS, "min": [HIGH_MIN_RULES, HIGH_MIN_PROBES], "hard": HARD,
            "pub": sorted(PUBLIC_GET), "pubw": sorted(PUBLIC_WRITE), "learn": LEARN, "probe": _PROBE.pattern}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


EXPECTED_HASH = "161931316341"        # 上面任何一個值改了就要一起換，並附站主核准
