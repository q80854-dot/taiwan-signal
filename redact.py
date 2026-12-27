"""文字遮蔽：要送到 Telegram、信件、通知中心或寫進日誌的文字，先把金鑰類內容換掉。只用標準函式庫，任何模組都可以用。
12/27 從 app.py 搬出並合一：錯誤告警、排程告警、日誌用同一套規則（原本各有一份，涵蓋範圍不同）。"""
import os
import re

_ENV_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASS", "DATABASE_URL", "DSN", "CREDENTIAL")
_URL_AUTH = re.compile(r"(://[^/\s:@]*):[^@\s/]+@")                                      # 網址裡的帳號密碼
# 名稱=值。有引號的值整段換掉（含空白），引號沒有收尾（訊息被截斷）就換到行尾；名稱是不是金鑰欄位由 _is_secret_name 看前文
_NAME = re.compile(r"(?:key|token|secret|password|passwd|pwd)=", re.IGNORECASE)
_VALUE = re.compile(r"(\\*)(['\"])(?:([\s\S]{0,2000}?)(?<!\\)\1\2|([^\n]*))|[^&\s'\"]+")
_GLUED = re.compile(r"(?:^|[^A-Za-z]|(?<=[a-z])(?=[A-Z]))(?i:api|app|access|auth|oauth|refresh|session|client|private|secret|service|bearer|bot"
                    r"|admin|user|db|pass|encryption|signing)$")                         # 常見的連寫，例如 apikey、accesstoken
_BEARER = re.compile(r"(\bBearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)
_BOT = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")                                          # Telegram Bot Token 格式


_cache = (None, ())            # (環境變數快照, 金鑰值)；整組一起換，多執行緒讀到的一定是同一組


def _env_values():
    """環境變數裡的金鑰值；長的先換，短值剛好是長值的一部分時才不會留下尾巴。
    每筆日誌都會用到：環境變數和上次一樣就沿用清單，有任何增刪改就重算。"""
    global _cache
    raw = getattr(os.environ, "_data", None)          # 底層字典，比對一次只要幾微秒；沒有這個屬性就每次重算
    snap, vals = _cache
    if raw is not None and snap == raw:
        return vals
    snap = dict(raw) if raw is not None else None
    vals = tuple(sorted({v for k, v in os.environ.items() if v and len(v) >= 8 and any(h in k.upper() for h in _ENV_HINTS)},
                        key=len, reverse=True))
    _cache = (snap, vals)
    return vals


def _is_secret_name(s, i) -> bool:
    """位置 i 起是 key=／token= 這類名稱；前面緊接英文字母時可能只是別的單字的尾巴（monkey=），
    大小寫交界（serviceKey）或常見連寫（apikey）仍算金鑰欄位。"""
    p = s[max(0, i - 24):i]
    return not (p[-1:].isascii() and p[-1:].isalpha()) or (p[-1].islower() and s[i].isupper()) or bool(_GLUED.search(p))


def _params(s, mark):
    out, pos = [], 0
    for m in _NAME.finditer(s):
        if m.start() < pos or not _is_secret_name(s, m.start()):       # 在剛換掉的值裡面，或不是金鑰欄位
            continue
        v = _VALUE.match(s, m.end())
        if not v or (v[2] and not (v[3] or v[4])):                     # 空值照原樣，查問題時看得出來是沒設定
            continue
        out += [s[pos:m.end()], v[1] or "", v[2] or "", mark, v[1] + v[2] if v[3] else ""]
        pos = v.end()
    return "".join(out) + s[pos:]


def text(s, mark: str = "***") -> str:
    """回傳遮蔽後的文字；其餘內容（錯誤類型、主機、路徑）保留，方便查問題。"""
    s = str("" if s is None else s)
    for v in _env_values():
        if v in s:
            s = s.replace(v, mark)
    s = _BOT.sub(mark, s)
    s = _URL_AUTH.sub(lambda m: f"{m[1]}:{mark}@", s)
    s = _params(s, mark)
    return _BEARER.sub(lambda m: m[1] + mark, s)
