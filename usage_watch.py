"""每個帳號的用量偵測（2026-12-26 站主要求：防止有人登入後用程式把資料整批抓走，拿去轉載或訓練 AI）。

protect.py 的頻率限制看的是「每個來源 IP」：會換 IP 的程式照樣可以用同一個帳號慢慢把全市場抓完。
這裡補上「每個帳號」的角度，只看一件事——今天（台北時間）這個帳號查了幾檔不同的個股：
  · 超過提醒門檻（預設 400 檔）：通知站主一次（Telegram，只有站主收得到），帳號照常使用。
  · 超過上限（預設 1,000 檔，全市場約一半）：這個帳號今天不能再查「新的」個股，已查過的照常；回 429 並說明明天恢復。
  · 站主帳號不受限制；站主可以在資安風控面板解除某個帳號當天的限制。

隱私（絕對規則 3：會員看了什麼，彼此與站主都不可見）：
  · 對外只有兩個數字（請求次數、不同個股數），而且只有「超過提醒門檻的帳號」才會出現在站主面板。
  · 為了算出「幾檔不同」，記憶體裡要暫時留著當天的比對表：代號先用當天隨機產生的金鑰雜湊過才放進去，
    不寫資料庫、不進日誌、任何 API 都不輸出；換日或重新啟動就清掉，金鑰也一起丟掉。
全部只在記憶體（正式環境是單一程序）；重新部署會歸零——刻意的取捨，不為了計數多寫資料庫。
"""
import hashlib
import logging
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import site_settings

logger = logging.getLogger(__name__)

_TPE = timezone(timedelta(hours=8))
MAX_SUBS = 5000              # 最多同時記這麼多個帳號（超過時丟掉查得最少的）
_lock = threading.Lock()
_state = {"day": "", "key": b"", "subs": {}}     # subs: sub -> {"codes": set[int], "req": int, "warned": bool, "limited_at": float, "released": bool}


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return max(lo, min(hi, v))


def env_codes() -> Dict[str, int]:
    """環境變數的值，沒設定就是 400／1000。站主在面板改過的，以面板為準（site_settings）。"""
    return {"warn": _env_int("USAGE_WARN_CODES", 400, 50, 100000), "limit": _env_int("USAGE_LIMIT_CODES", 1000, 0, 100000)}


def warn_codes() -> int:
    return site_settings.get("warn_codes")


def limit_codes() -> int:
    """0＝不自動限制（只提醒）。上限不會低於提醒門檻。"""
    v = site_settings.get("limit_codes")
    return 0 if v == 0 else max(v, warn_codes())


def _today() -> str:
    return datetime.now(_TPE).strftime("%Y-%m-%d")


def _roll(day: str) -> None:
    """換日：整張表與當天的雜湊金鑰一起丟掉（呼叫端已持有鎖）。"""
    if _state["day"] != day:
        _state["day"], _state["key"], _state["subs"] = day, secrets.token_bytes(16), {}


def _h(code: str) -> int:
    return int.from_bytes(hashlib.blake2s(code.upper().encode("utf-8", "ignore")[:16], key=_state["key"],
                                          digest_size=8).digest(), "big")


def _alert(sub: str, n: int, limited: bool) -> None:
    """通知站主（背景執行，不拖慢請求）。訊息只有帳號與數量，沒有任何個股。"""
    def run():
        try:
            who = sub[:6] + "…"
            try:
                import members
                m = members.get_member(sub) or {}
                who = f"{m.get('name') or ''}（{m.get('email') or who}）"
            except Exception:
                pass
            import scheduled_jobs
            tail = (f"已達上限，這個帳號今天不能再查新的個股（已查過的照常）。確認是正常使用的話，可到「系統工具 › 資安風控」解除。"
                    if limited else f"已超過提醒門檻（{warn_codes()} 檔），帳號照常使用；到 {limit_codes() or '—'} 檔會自動限制。")
            scheduled_jobs._notify_owner(f"🛡 用量偵測：會員 {who} 今天已查詢 {n} 檔不同的個股。{tail}", "warning", private=True)
        except Exception as e:
            logger.warning(f"usage_watch alert: {type(e).__name__}")
    threading.Thread(target=run, name="usage-alert", daemon=True).start()


def note(sub: str, code: Optional[str] = None) -> bool:
    """記一次請求；code 有值＝這次查的是某一檔個股。回傳 False＝這次要擋下（帳號今天已達上限，而且這檔是新的）。
    任何例外都放行（偵測壞掉不能把會員擋在外面）。"""
    if not sub:
        return True
    try:
        fire = None
        with _lock:
            _roll(_today())
            subs = _state["subs"]
            e = subs.get(sub)
            if e is None:
                if len(subs) >= MAX_SUBS:
                    for k in sorted(subs, key=lambda k: len(subs[k]["codes"]))[:MAX_SUBS // 10]:
                        if not subs[k]["warned"]:
                            subs.pop(k, None)
                e = subs[sub] = {"codes": set(), "req": 0, "warned": False, "limited_at": 0.0, "released": False}
            e["req"] += 1
            if not code:
                return True
            hv = _h(str(code))
            if hv in e["codes"]:
                return True
            lim = limit_codes()
            if lim and not e["released"] and len(e["codes"]) >= lim:
                if not e["limited_at"]:
                    e["limited_at"] = time.time()
                    fire = (len(e["codes"]), True)
                ok = False
            else:
                e["codes"].add(hv)
                ok = True
                if not e["warned"] and len(e["codes"]) >= warn_codes():
                    e["warned"] = True
                    fire = (len(e["codes"]), False)
        if fire:
            _alert(sub, fire[0], fire[1])
        return ok
    except Exception as ex:
        logger.warning(f"usage_watch note: {type(ex).__name__}")
        return True


def release(sub: str) -> bool:
    """站主解除某個帳號當天的限制（當天不再自動限制；隔天重新計算）。"""
    with _lock:
        _roll(_today())
        e = _state["subs"].get(sub)
        if not e:
            return False
        e["released"], e["limited_at"] = True, 0.0
        return True


def flagged() -> List[Dict]:
    """超過提醒門檻的帳號（給站主面板）：只有帳號識別與兩個數字。"""
    with _lock:
        _roll(_today())
        out = [{"sub": s, "codes": len(e["codes"]), "req": e["req"], "limited": bool(e["limited_at"]),
                "released": bool(e["released"])}
               for s, e in _state["subs"].items() if e["warned"] or e["limited_at"]]
    return sorted(out, key=lambda r: -r["codes"])[:50]


def summary() -> Dict:
    rows = []
    for r in flagged():
        name = email = ""
        try:
            import members
            m = members.get_member(r["sub"]) or {}
            name, email = m.get("name") or "", m.get("email") or ""
        except Exception:
            pass
        rows.append({"id": r["sub"], "name": name, "email": email, "codes": r["codes"], "req": r["req"],
                     "limited": r["limited"], "released": r["released"]})
    with _lock:
        tracked = len(_state["subs"])
    return {"day": _today(), "warn": warn_codes(), "limit": limit_codes(), "tracked": tracked, "flagged": rows}


def reset() -> None:
    """測試用。"""
    with _lock:
        _state["day"], _state["key"], _state["subs"] = "", b"", {}
