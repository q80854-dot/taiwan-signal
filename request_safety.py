"""網頁請求的共用小工具：本體格式、固定時間比對、來源識別。只依賴 Flask，不可 import 其他專案模組（各層都會用到它）。"""
import hmac
import ipaddress

from flask import request


# ───────── 輸入 ─────────
def json_body() -> dict:
    """請求本體的 JSON 物件；沒有本體、不是 JSON，或最外層不是物件，都當成空物件，由端點回原本的「缺少欄位」訊息。"""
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
