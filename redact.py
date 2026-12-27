"""文字遮蔽：要送到 Telegram、信件、通知中心或寫進日誌的文字，先把金鑰類內容換掉。只用標準函式庫，任何模組都可以用。
12/27 從 app.py 搬出並合一：錯誤告警、排程告警、日誌用同一套規則（原本各有一份，涵蓋範圍不同）。"""
import os
import re

_ENV_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASS", "DATABASE_URL", "DSN", "CREDENTIAL")
_URL_AUTH = re.compile(r"(://[^/\s:@]*):[^@\s/]+@")                                      # 網址裡的帳號密碼
_PARAM = re.compile(r"((?:key|token|secret|password|passwd|pwd)=['\"]?)[^&\s'\"]+", re.IGNORECASE)
_BEARER = re.compile(r"(\bBearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)
_BOT = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")                                          # Telegram Bot Token 格式


def _env_values():
    """環境變數裡的金鑰值；長的先換，短值剛好是長值的一部分時才不會留下尾巴。"""
    vals = {v for k, v in os.environ.items() if v and len(v) >= 8 and any(h in k.upper() for h in _ENV_HINTS)}
    return sorted(vals, key=len, reverse=True)


def text(s, mark: str = "***") -> str:
    """回傳遮蔽後的文字；其餘內容（錯誤類型、主機、路徑）保留，方便查問題。"""
    s = str("" if s is None else s)
    for v in _env_values():
        if v in s:
            s = s.replace(v, mark)
    s = _BOT.sub(mark, s)
    s = _URL_AUTH.sub(lambda m: f"{m[1]}:{mark}@", s)
    s = _PARAM.sub(lambda m: m[1] + mark, s)
    return _BEARER.sub(lambda m: m[1] + mark, s)
