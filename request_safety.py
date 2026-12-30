"""網頁請求的共用小工具：本體格式、固定時間比對、來源識別。只依賴 Flask，不可 import 其他專案模組（各層都會用到它）。"""
import hmac
import ipaddress
import math
import re

from flask import jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge


# ───────── 輸入 ─────────
RAW_BODY = {"/api/admin/manual_import"}          # 本體就是檔案內容的端點
OWN_CHECK = "/api/trading/"                      # 交易安全中心自己檢查來源與本體，回應方式由它的測試固定


MAX_DEPTH = 40                                   # 巢狀層數上限；站上最深的格式（畫線）只有個位數
MAX_NUMBER = 10 ** 18
_BAD_TEXT = re.compile("[\x00\ud800-\udfff]")      # 不是有效文字：空字元、落單的代理字元


def text_ok(s: str) -> bool:
    return not _BAD_TEXT.search(s)


def plain_values(v) -> bool:
    """JSON 內容只含一般的文字與數字、層數合理。逐層檢查，不用遞迴。"""
    level, depth = [v], 0
    while level:
        depth += 1
        if depth > MAX_DEPTH:
            return False
        nxt = []
        for x in level:
            if isinstance(x, dict):
                if not all(map(text_ok, x)):
                    return False
                nxt.extend(x.values())
            elif isinstance(x, list):
                nxt.extend(x)
            elif isinstance(x, str):
                if not text_ok(x):
                    return False
            elif isinstance(x, (int, float)) and not (math.isfinite(x) if isinstance(x, float) else abs(x) <= MAX_NUMBER):
                return False
        level = nxt
    return True


def printable(s) -> str:
    """寫進日誌前把換行等控制字元換掉，一筆紀錄維持一行。"""
    return "".join(c if c.isprintable() else "?" for c in str(s or ""))[:300]


def require_object():
    """before_request（登入牆之後）：寫入 /api/ 時，有本體就必須是 JSON 物件，否則一律 400、端點不執行。
    放在這裡而不是各端點裡：之後新增的端點自動涵蓋，也不會被當成「做到一半」而留下操作紀錄。沒有本體照常放行。"""
    p = request.path
    if request.method not in ("POST", "PUT", "PATCH", "DELETE") or not p.startswith("/api/") or p in RAW_BODY or p.startswith(OWN_CHECK):
        return None
    try:
        if not request.get_data(cache=True):
            return None
        b = request.get_json(silent=True)
        if isinstance(b, dict) and plain_values(b):
            return None
    except RecursionError:
        pass
    except RequestEntityTooLarge:
        return None                              # 超過大小上限：由端點照原本的方式回應
    return jsonify({"error": "格式不正確：內容必須是 JSON 物件"}), 400


def json_body() -> dict:
    """請求本體的 JSON 物件；沒有本體時是空物件（有本體但不是物件的，require_object 已先擋下）。"""
    b = request.get_json(silent=True)
    return b if isinstance(b, dict) else {}


def same_text(a, b) -> bool:
    """固定時間比對兩段文字。先轉成位元組再比，任何字元都能正常比對。"""
    return hmac.compare_digest(str(a or "").encode("utf-8", "surrogatepass"), str(b or "").encode("utf-8", "surrogatepass"))


# ───────── 來源識別 ─────────
def client_ip() -> str:
    """這次請求的來源位址。12/27 從四個模組合一，判斷順序不變：
    CF-Connecting-IP（邊緣設定）→ X-Forwarded-For 最右段（最接近應用的代理附上；最左段是用戶端可以自己填的，不用）→ 連線位址。"""
    cf = (request.headers.get("CF-Connecting-IP") or "").strip()
    xff = (request.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
    return cf or xff or request.remote_addr or "?"


def rate_key(ip: str = None) -> str:
    """次數限制用的來源鍵。IPv4＝位址本身；IPv6＝所在 /64 網段的起始位址（一個用戶通常分到整個 /64），
    仍是合法位址，登入偵測照樣能換算網段。解析不了的值原樣使用。"""
    ip = client_ip() if ip is None else ip
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if a.version == 4:
        return ip
    if a.ipv4_mapped:
        return str(a.ipv4_mapped)
    return str(ipaddress.ip_network((int(a), 64), strict=False).network_address)
