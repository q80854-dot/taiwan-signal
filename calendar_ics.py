"""財經日曆的一件事 → 手機行事曆（2027-01-01，站主核准）。

· 只放事件名稱、日期時刻、地點與官方來源；不放股利金額、前次值、實際值等行情或統計數字。
· 時刻照官方公布的台北時間換成 UTC；官方沒有給時刻的列為全天，不自己編一個時間。
· 有時刻的結束時間先填開始後 30 分鐘（很多手機的行事曆一定要有結束時間），檔案與畫面都會寫明這不是官方公布的。
· 同一件事重複加，UID 相同，不會多一筆；改期後是另一件事（編號含日期），所以畫面會說明不會自動跟著改期。
"""
import hashlib
import re
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional
from urllib.parse import urlencode

_TPE = timezone(timedelta(hours=8))
CTY = {"TW": "台灣", "US": "美國", "EU": "歐元區", "JP": "日本", "CN": "中國", "GB": "英國"}
# 提醒：鍵 → (說明, 檔案裡的寫法, 相對開始時間)，第一個是預設。全天的事從當天 0 時起算。
# 「當天早上」是開始之後的提醒，只有 Apple 行事曆確定支援（它內建的全天提醒就是這種寫法），其他行事曆不給選
ALARMS = {"timed": {"m30": ("30 分鐘前", "-PT30M", timedelta(minutes=-30)), "at": ("開始時", "PT0S", timedelta(0)),
                    "d1": ("前一天同一時刻", "-P1D", timedelta(days=-1)), "none": ("不提醒", None, None)},
          "day": {"eve": ("前一天晚上 8 點", "-PT4H", timedelta(hours=-4)), "morn": ("前一天早上 8 點", "-PT16H", timedelta(hours=-16)),
                  "am": ("當天早上 8 點", "PT8H", timedelta(hours=8)), "none": ("不提醒", None, None)}}
APPLE_ONLY = ("am",)
WEST = timedelta(hours=20)         # 台北（+8）和最晚的時區（-12）差 20 小時
BLOCK = timedelta(minutes=30)      # 官方只公布開始時刻；部分手機沒有結束時間就匯入失敗，先填 30 分鐘並說明
NOTE = "日期與時間可能調整，以官方公告為準。"
_HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_CTRL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\u0085\u2028\u2029]")


def _clean(s) -> str:
    return _CTRL.sub(" ", str(s or "")).encode("utf-8", "ignore").decode("utf-8").strip()


def _esc(s) -> str:
    """RFC 5545 §3.3.11 文字欄位的跳脫。"""
    return _clean(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """一行最多 75 位元組，超過就折行；不從中文字的中間切開。"""
    out, cur, n = [], "", 0
    for ch in line:
        w = len(ch.encode("utf-8"))
        if n + w > 75:
            out.append(cur)
            cur, n = " ", 1
        cur, n = cur + ch, n + w
    return "\r\n".join(out + [cur])


def _last(e: Dict) -> str:
    """最後一天；日期格式不對就當成只有當天，不可以因此整個加不進去。"""
    import calendar_store as cs
    x = str(cs.span_end(e))
    try:
        return x if date.fromisoformat(x).isoformat() == x and x >= e["date"] else e["date"]
    except ValueError:
        return e["date"]


def title(e: Dict) -> str:
    t = _clean(e.get("title"))
    if e.get("cat") in ("macro", "cb") and not re.match(r"^(聯準會|台灣|美國|歐洲|歐元區|日本|中國|英國)", t):
        t = f"{CTY.get(e.get('country'), '')} {t}".strip()
    if e.get("cat") == "disp" and _last(e) > e["date"]:
        t = t.replace("開始處置", "處置期間")          # 整段都標「開始」會看錯
    code = _clean(e.get("code"))
    return f"{t}（{code}）" if code and code not in t else t


def span(e: Dict) -> Dict:
    """{"day": 是否全天, "start", "end"}；全天的 end 是最後一天的隔天（RFC 5545 的寫法）。"""
    last = _last(e)
    if e.get("time") and _HM.match(str(e["time"])) and last == e["date"]:
        t = datetime.strptime(f"{e['date']} {e['time']}", "%Y-%m-%d %H:%M").replace(tzinfo=_TPE)
        return {"day": False, "start": t, "end": t + BLOCK}
    d = datetime.strptime(e["date"], "%Y-%m-%d").date()
    return {"day": True, "start": d, "end": datetime.strptime(last, "%Y-%m-%d").date() + timedelta(days=1)}


def over(e: Dict, now: datetime) -> bool:
    """已經過了的事不能再加。跨好幾天的看最後一天。"""
    import calendar_store as cs
    last, today = _last(e), now.strftime("%Y-%m-%d")
    return last < today or (last == e["date"] == today and cs._passed(e, now))


def till(e: Dict) -> int:
    """到什麼時候就不能再加（和 over 同一個判斷），給畫面在送出前再看一次。毫秒。"""
    last = _last(e)
    if last == e["date"] and e.get("time") and not (e.get("detail") or {}).get("after_meeting"):
        t = datetime.strptime(f"{last} {e['time']}", "%Y-%m-%d %H:%M")
    else:
        t = datetime.strptime(last, "%Y-%m-%d") + timedelta(days=1)
    return int(t.replace(tzinfo=_TPE).timestamp() * 1000)


def hint(e: Dict) -> List[str]:
    """加入之前要先知道的事：時刻、日期是不是還沒定案。畫面和檔案用同一份。"""
    s, out = span(e), []
    if not s["day"]:
        out.append("官方只公布開始時刻，結束先填 30 分鐘")
    if s["day"] and e.get("time"):
        out.append(f"第一天 {_clean(e['time'])} 開始（台北時間），官方沒有列出結束時刻，先列為全天")
    elif s["day"] and e.get("cat") in ("macro", "cb", "conf", "agm"):
        out.append(f"官方沒有列出確切時刻，先列為全天{'（' + _clean(e['tz_note']) + '）' if e.get('tz_note') else ''}")
    if tentative(e):
        out.append("日期尚未定案")
    return out


def tentative(e: Dict) -> bool:
    return bool((e.get("detail") or {}).get("date_note"))


def note(e: Dict) -> List[str]:
    D, S = e.get("detail") or {}, e.get("source") or {}
    out = ([f"資料期：{_clean(e['period'])}"] if e.get("period") else []) + hint(e) + [NOTE]
    if S.get("name"):
        out.append(f"來源：{_clean(S['name'])}")
    url = D.get("url") or S.get("url") or ""
    if re.match(r"^https://[^\s]+$", str(url)):
        out.append(str(url))
    return out


def _place(e: Dict) -> str:
    D = e.get("detail") or {}
    return _clean(D.get("place")) if e.get("cat") in ("conf", "agm") else ""


def _fmt(s: Dict, k: str) -> str:
    return s[k].strftime("%Y%m%d") if s["day"] else s[k].astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def alarms(e: Dict, now: Optional[datetime] = None) -> Dict[str, tuple]:
    """可選的提醒；給了 now 就拿掉時間已經過了的（選了也不會響）。
    全天的事照裝置所在時區的 0 時起算（RFC 5545 3.6.6），比台北晚的時區可能還沒到，所以多留 20 小時，由畫面依裝置時間再濾一次。"""
    day = span(e)["day"]
    return {k: v for k, v in ALARMS["day" if day else "timed"].items()
            if now is None or v[1] is None or rings(e, k) + (WEST if day else timedelta(0)) > now}


def rings(e: Dict, k: str) -> Optional[datetime]:
    """這個提醒會在什麼時候響；不提醒回 None。有時刻的是台北時間；全天的是裝置所在地的同一個鐘面時間。"""
    s = span(e)
    v = ALARMS["day" if s["day"] else "timed"][k]
    t = datetime.combine(s["start"], datetime.min.time(), _TPE) if s["day"] else s["start"]
    return None if v[1] is None else t + v[2]


def ics(e: Dict, alarm: str = "none", now: Optional[datetime] = None) -> str:
    s, now = span(e), now or datetime.now(_TPE)
    uid = hashlib.sha256(str(e["id"]).encode("utf-8")).hexdigest()[:32]
    d = ";VALUE=DATE" if s["day"] else ""
    L = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Taiwan Signal//Calendar//ZH", "CALSCALE:GREGORIAN",
         "BEGIN:VEVENT", f"UID:{uid}@taiwan-signal", f"DTSTAMP:{now.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}", f"DTSTART{d}:{_fmt(s, 'start')}", f"DTEND{d}:{_fmt(s, 'end')}"]
    L.append(f"SUMMARY:{_esc(title(e))}")
    L.append("DESCRIPTION:" + "\\n".join(_esc(x) for x in note(e)))
    if _place(e):
        L.append(f"LOCATION:{_esc(_place(e))}")
    if tentative(e):
        L.append("STATUS:TENTATIVE")
    L.append("TRANSP:TRANSPARENT")                    # 不把使用者的時段標成忙碌
    trig = alarms(e)[alarm][1]
    if trig:
        L += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_esc(title(e))}", f"TRIGGER:{trig}", "END:VALARM"]
    return "\r\n".join(_fold(x) for x in L + ["END:VEVENT", "END:VCALENDAR"]) + "\r\n"


def google(e: Dict) -> str:
    """Google 日曆的新增頁網址；由使用者自己按下才會開，只帶上面那些公開內容。"""
    s = span(e)
    q = {"action": "TEMPLATE", "text": title(e), "dates": f"{_fmt(s, 'start')}/{_fmt(s, 'end')}", "details": "\n".join(note(e)), "trp": "false"}      # trp=false：不標成忙碌
    if _place(e):
        q["location"] = _place(e)
    return "https://calendar.google.com/calendar/render?" + urlencode(q)


def info(e: Dict, now: Optional[datetime] = None) -> Dict:
    """給畫面確認用：要加進去的名稱、時間與可選的提醒。"""
    s = span(e)
    return {"id": e["id"], "title": title(e), "day": s["day"], "date": e["date"], "time": None if s["day"] else e["time"],
            "to": (s["end"] - timedelta(days=1)).isoformat() if s["day"] else e["date"], "place": _place(e), "hint": hint(e), "till": till(e),
            "alarms": [[k, v[0], f"{rings(e, k):%Y-%m-%d %H:%M}" if v[1] else None, k in APPLE_ONLY] for k, v in alarms(e, now).items()], "google": google(e)}
