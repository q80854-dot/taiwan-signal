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
