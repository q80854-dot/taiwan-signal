"""證交所報表端點連線：主機 www.twse.com.tw 失敗時，改用證交所另一台主機 wwwc.twse.com.tw 取同一份報表。

★ 2026-12-01 查證（docs/ai-governance/DECISION_LOG.md OPS-1201-TWSE-WWW-4）：
- 2026-11-30 19:00～2026-12-01 12:12（台北）www.twse.com.tw 從 Render 持續逾時或回非 JSON。
- wwwc.twse.com.tw 是證交所同網域的另一台主機（IP 不同：www 220.229.103.152、wwwc 122.147.34.31），
  提供同一套報表。2026-11-30 三大法人 T86 兩邊逐檔比對 1,354／1,354 列完全相同。
- 舊路徑 /fund/… 在 wwwc 會 302 轉址，要改用 /rwd/zh/fund/…（兩台主機都支援）；
  /exchangeReport/MI_MARGN、/announcement/…、/indicesReport/MI_5MINS_HIST、/rwd/zh/… 原路徑即可。

規則：只有主機失敗（連線錯誤、逾時、非 200、回應不是 JSON）才改用 wwwc；回應是 JSON 但 stat 不是 OK
（該日無資料）照原樣交回呼叫端，不換主機。主機失敗後 20 分鐘內直接走 wwwc，不再白等主機逾時。
"""
import logging
import threading
import time
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import requests

logger = logging.getLogger(__name__)

PRIMARY = "www.twse.com.tw"
ALT = "wwwc.twse.com.tw"
COOLDOWN = 1200
_down_until = 0.0
_alt_used = {"n": 0, "last": None}


def www_down() -> bool:
    return time.time() < _down_until


_cool_lock = threading.Lock()      # 冷卻的設定與清除用同一把鎖（12/08 第 3 輪審查：比較與清除之間不被插入新冷卻）


def mark_down(why: str):
    global _down_until
    with _cool_lock:
        if not www_down():
            logger.warning(f"www.twse.com.tw 連線失敗（{str(why)[:100]}），{COOLDOWN // 60} 分鐘內改用證交所備用主機 {ALT}")
        _down_until = time.time() + COOLDOWN


def alt_url(url: str) -> Optional[str]:
    """www.twse.com.tw 的網址 → wwwc.twse.com.tw 的同一份報表；不是證交所主站網址回 None。"""
    p = urlsplit(url)
    if (p.hostname or "").lower() != PRIMARY:
        return None
    path = p.path
    if path.startswith("/fund/"):
        path = "/rwd/zh" + path
    return urlunsplit((p.scheme, ALT, path, p.query, p.fragment))


def _is_json(r) -> bool:
    try:
        r.json()
        return True
    except Exception:
        return False


def _bad_content(url: str, why: str):
    try:
        import source_health
        source_health.mark_bad_content(url, why)
    except Exception:
        pass


def get(url: str, **kw):
    """同 requests.get；證交所主站失敗時改用備用主機。兩邊都失敗時丟出最後一個例外或回最後一個回應。"""
    kw.setdefault("timeout", (5, 40))          # 呼叫端漏寫逾時也不會無限等
    alt = alt_url(url)
    if alt is None:
        return requests.get(url, **kw)
    if not www_down():
        try:
            r = requests.get(url, **kw)
            if r.status_code == 200 and _is_json(r):
                return r
            why = f"HTTP {r.status_code}" if r.status_code != 200 else "回應不是 JSON"
            if r.status_code == 200:
                _bad_content(url, "HTTP 200 但回應不是 JSON（可能被限流）")
        except Exception as e:
            why = f"{type(e).__name__} {str(e)[:80]}"
        mark_down(why)
    r2 = requests.get(alt, **kw)
    if r2.status_code == 200 and not _is_json(r2):
        _bad_content(alt, "HTTP 200 但回應不是 JSON（可能被限流）")
    _alt_used["n"] += 1
    _alt_used["last"] = time.time()
    return r2


class HostsFailed(Exception):
    """get_both()：兩台主機都沒拿到 JSON 報表。訊息逐台寫出原因（例如「www：ReadTimeout；wwwc：HTTP 307」）。"""


def _why(r=None, e=None) -> str:
    if e is not None:
        return f"{type(e).__name__} {str(e)[:60]}"
    if r.status_code == 307:
        return "HTTP 307（證交所安全阻擋頁，疑似短時間請求過多）"
    return f"HTTP {r.status_code}" if r.status_code != 200 else "回應不是 JSON"


def get_both(url: str, deadline: Optional[float] = None, usable=None, first_read: Optional[float] = None, **kw):
    """★ 2026-12-08：重要報表（三大法人 T86）用。和 get() 一樣先試「目前該先試」的主機
    （www 冷卻中先試 wwwc，否則先試 www），但先試的那台失敗時，一定再試另一台——
    get() 在 www 冷卻期間只會試 wwwc，wwwc 剛好也失敗就整個放棄。
    實例（12/08 08:20 綜合定案）：www 於 08:02 逾時進入冷卻，08:20 抓 T86 只試 wwwc，
    wwwc 失敗後就沒有三大法人資料；同一時段 www 其實可能已恢復（09:03 重試即取得 1,346 檔）。
    另外實測 wwwc 短時間連續請求會回 HTTP 307 安全阻擋頁（沒有轉址目標，不是真的轉址）。
    回傳第一個「HTTP 200 且是 JSON」的回應（stat 不是 OK 也照樣交回，由呼叫端判斷該日無資料）；
    兩台都失敗丟 HostsFailed。不是證交所主站網址就直接 requests.get。
    deadline：超過這個時間點就不再開始下一台的請求。usable(json)：回應內容能否直接採用，不能用就改試另一台；
    兩台都不能用時交回最後一份 JSON 回應，由呼叫端判斷（12/08 Codex 審查 #4：例如 stat 是「系統忙碌」）。
    first_read：先試的那台最多等幾秒沒回應就換另一台（12/27 階段 3：曾白等 40 秒）；另一台維持原本的讀取逾時。
    冷卻中 www 補試失敗不延長冷卻；補試成功就結束冷卻（www 已恢復，其他報表也改回 www；12/08 審查）。"""
    kw.setdefault("timeout", (5, 40))
    alt = alt_url(url)
    if alt is None:
        return requests.get(url, **kw)
    global _down_until
    seen_until = _down_until                   # 第 2 輪審查：排序與「是否冷卻中」用同一次讀取的結果
    was_down = time.time() < seen_until
    order = [(alt, False), (url, True)] if was_down else [(url, True), (alt, False)]
    whys, fallback = [], None
    for i, (u, is_www) in enumerate(order):
        kk = dict(kw)
        if first_read and i == 0 and isinstance(kk.get("timeout"), tuple):
            kk["timeout"] = (kk["timeout"][0], min(kk["timeout"][1], first_read))
        if deadline is not None:
            left = deadline - time.time()
            if left <= 6:                       # 剩不到一次連線＋讀取的最短時間，不再開始新請求
                whys.append(f"{'www' if is_www else 'wwwc'}：超過時間上限未試")
                continue
            t = kk.get("timeout")
            if isinstance(t, tuple) and len(t) == 2:
                kk["timeout"] = (t[0], max(1, min(t[1], left - t[0])))   # 讀取逾時不超過剩餘時間
        try:
            r = requests.get(u, **kk)
            if r.status_code == 200 and _is_json(r):
                if usable is not None and not usable(r.json()):
                    fallback = r
                    whys.append(f"{'www' if is_www else 'wwwc'}：stat {str((r.json() or {}).get('stat'))[:30]}")
                    continue
                if is_www and was_down:
                    with _cool_lock:
                        if _down_until == seen_until:    # 期間別的請求重新設了冷卻（新的失敗）就不清
                            _down_until = 0.0
                            logger.info(f"{PRIMARY} 補試成功，結束冷卻")
                if not is_www:
                    _alt_used["n"] += 1
                    _alt_used["last"] = time.time()
                return r
            why = _why(r)
            if r.status_code == 200:
                _bad_content(u, "HTTP 200 但回應不是 JSON（可能被限流）")
        except Exception as e:
            why = _why(e=e)
        whys.append(f"{'www' if is_www else 'wwwc'}：{why}")
        if is_www and not was_down:
            mark_down(why)
    if fallback is not None:
        logger.info(f"證交所報表兩台主機都沒有可直接採用的回應：{'；'.join(whys)[:200]}")
        return fallback
    raise HostsFailed("；".join(whys))


def status() -> dict:
    return {"www_down": www_down(), "down_until": _down_until or None, "alt_used": dict(_alt_used),
            "last_probe": dict(_last_probe) or None}


# ───────── 備用主機自我測試（2026-12-01，使用者要求「做一次 wwwc 的測試」） ─────────
# 主站正常時根本用不到 wwwc，等到主站故障才發現備用主機也連不上就太晚了。
# 這裡定期（部署啟動後一次、每個交易日 08:05 一次）直接向 wwwc 抓兩份小報表，
# 結果寫日誌與 meta「twse_alt_probe」；兩份路徑分別代表「原路徑」與「/fund/ 改 /rwd/zh/fund/」兩種對應方式。
_PROBE_URLS = (
    ("處置股票（原路徑）", "https://www.twse.com.tw/announcement/punish?response=json"),
    ("三大法人買賣金額（/fund/→/rwd/zh/fund/）", "https://www.twse.com.tw/fund/BFI82U?response=json&type=day"),
)
_last_probe: dict = {}


def probe(timeout: int = 20) -> dict:
    """直接連備用主機（不經主站），回傳每份報表的結果；不改變主站冷卻狀態。"""
    items = []
    for name, url in _PROBE_URLS:
        alt = alt_url(url)
        t0 = time.time()
        it = {"name": name, "url": alt, "ok": False}
        try:
            r = requests.get(alt, headers={"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json"}, timeout=timeout)
            it["http"] = r.status_code
            j = r.json() if r.status_code == 200 else {}
            it["stat"] = j.get("stat")
            it["rows"] = len(j.get("data") or j.get("tables") or [])
            # 測的是「連得上、拿得到證交所 JSON 報表」：HTTP 200 且是 JSON 即算成功；
            # stat 不是 OK（例如當天尚未公布）照實記下，不算連線失敗
            it["ok"] = r.status_code == 200 and isinstance(j, dict) and "stat" in j
        except Exception as e:
            it["err"] = f"{type(e).__name__} {str(e)[:100]}"
        it["ms"] = int((time.time() - t0) * 1000)
        items.append(it)
    out = {"ok": all(i["ok"] for i in items), "at": time.time(), "items": items}
    _last_probe.clear()
    _last_probe.update(out)
    brief = "；".join(f"{i['name']} {'成功' if i['ok'] else '失敗'}"
                     f"（HTTP {i.get('http', '—')}、stat {i.get('stat', '—')}、{i.get('rows', 0)} 列、{i['ms']} ms"
                     f"{'、' + i['err'] if i.get('err') else ''}）" for i in items)
    (logger.info if out["ok"] else logger.warning)(f"證交所備用主機 {ALT} 測試：{'全部成功' if out['ok'] else '有失敗'}｜{brief}")
    try:
        from state_store import store
        store.set_meta("twse_alt_probe", out)
    except Exception:
        pass
    return out
