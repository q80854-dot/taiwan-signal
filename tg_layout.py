"""站主通知的版面（2026-12-31 站主：訊息要能快速閱讀、好整理）。

一則通知固定四段：① 輕重｜分類 ② 粗體重點 ③ 內文（「影響：」「處置：」這類小標加粗，太長就摺疊）④ 標籤與對應頁面連結。
只排版，不改字、不刪資訊；長度超過 Telegram 單則上限時，截斷處會寫明其餘到網站看。
標籤（#資料來源 #需要處理）點一下就能在對話裡只看同一類。只用標準函式庫。
"""
import html
import os
import re
from datetime import datetime, timedelta, timezone

LEVELS = {"error": "需要處理", "warning": "留意", "info": "知會"}
# 由上往下比對，第一個符合的就是分類。先看第一行（重點），看不出來才看全文。
_CATS = (
    # 掃描、報告、停損、資安這些工作沒跑到要馬上知道：照工作名稱分到那一類，不歸在「排程」（排程類會合併、深夜靜音）
    ("排程", r"^排程工作(?!「[^」]*(?:掃描|定案|報告|停損|到價|下單|部位|持倉|推播|公告通知|資安|弱點|重大操作|停市|上線版本))"),
    ("資安", r"登入|密碼|兩步驟|套件弱點|漏洞|資安|凍結|可疑|金鑰|異常流量|備援碼|重大操作|上線版本核對"),
    ("推播", r"推播(?!.*暫停新)|投遞|盤[前後]報告|補發報告|公告通知|沒有收到 Telegram|未收到|補送|段落"),
    ("自選股", r"自選股|到價提醒|月營收|營收 .*年增|除權息|注意股|處置股"),
    ("持倉", r"盤中警示|模擬下單|部位頁|部位股數|分批出場|停損|停利|觸及|進行中訊號|持倉|熔斷|風控|風險上限|虧損|未平倉|盤中(?:停損停利)?安全網|即時監看"),
    ("掃描", r"掃描|臨時停市偵測|定案|訊號|觀察名單|股票母體|法人加減分|本次暫停新單"),
    ("會員", r"新會員|問題回報|用量偵測"),
    ("備份", r"備份"),
    ("主機", r"記憶體|處理器|資料庫|重新啟動|重啟|磁碟|健檢|留意事項"),
    ("資料來源", r"來源|抓取|連不上|連線|官方|資料落後|日 ?K|K ?線|備援|日曆|總經|ETF|法人|融資|行情|證交所|櫃買|期交所|MIS|FRED|Yahoo"),
    ("市場", r"大盤|指數|美股|波動|VIX"),
)
_CATS = tuple((n, re.compile(p)) for n, p in _CATS)
_PAGE = {"持倉": ("positions", "打開持倉"), "掃描": ("signals", "打開今日訊號"), "自選股": ("watchlist", "打開自選股"),
         "會員": ("members", "打開會員管理"), "市場": ("marketoverview", "打開市場總覽")}
_LOUD_INFO = {"持倉", "自選股", "市場"}      # 這幾類就算是「知會」也要有聲音；其餘知會靜音送達
_NIGHT_QUIET = {"資料來源", "主機", "排程", "備份", "系統"}      # 深夜收到「留意」不響的類別
_LABEL = re.compile(r"^((?:[•・▪\-] ?)?)([\u4e00-\u9fff]{2,8})：(?=\S)", re.M)
MAX = 4096
_WHOLE, _HEAD_MAX = 30, 46        # 第一行在 30 字內整行當重點；更長就在 46 字內找斷點
_FOLD_LINES, _FOLD_CHARS, _KEEP = 9, 600, 4
_MORE = "…（其餘請到網站查看）"


def esc(s) -> str:
    return html.escape(str("" if s is None else s), quote=False)


def base_url() -> str:
    b = (os.environ.get("PUBLIC_BASE_URL", "").strip() or os.environ.get("RENDER_EXTERNAL_URL", "").strip()).rstrip("/")
    return b if re.fullmatch(r"https://[A-Za-z0-9.\-]+(?::\d+)?", b) else ""


def link(page: str, label: str) -> str:
    b = base_url()
    return f'<a href="{b}/#{page}">{esc(label)}</a>' if b else ""


def category(message: str) -> str:
    head = message.split("\n", 1)[0]
    for part in (head, message):
        for name, rx in _CATS:
            if rx.search(part):
                return name
    return "系統"


def _hour() -> int:
    return datetime.now(timezone(timedelta(hours=8))).hour


def _stamp() -> str:
    """這則通知發出的台北時間（MM/DD HH:MM）。放在頁尾，讓站主一眼看出新舊——
    同一件事的告警有去重窗，收到時不一定是剛發生；標出發出時間就不會把舊的當成新的。"""
    return datetime.now(timezone(timedelta(hours=8))).strftime("%m/%d %H:%M")


def quiet(message: str, level: str) -> bool:
    """靜音送達（看得到、不響）：「知會」等級，以及深夜 23:00～06:59 不急的「留意」。
    持倉、自選股、市場的知會照常有聲音；「需要處理」、資安、掃描、推播不論幾點都有聲音。"""
    cat = category(message)
    if level == "warning":
        return cat in _NIGHT_QUIET and (_hour() >= 23 or _hour() < 7)
    return level == "info" and cat not in _LOUD_INFO


def title(message: str, level: str, clean=lambda s: s) -> str:
    """網頁通知與備援信用的標題，分法和 Telegram 一樣：「留意｜資料來源」。"""
    try:
        return f"{LEVELS.get(level, '知會')}｜{category(clean(str(message)) or str(message))}"
    except Exception:
        return LEVELS.get(level, "知會")


def split_head(message: str):
    """取第一行當重點；第一行太長就在第一個句號、分號或冒號斷開，沒有才用逗號（不在括號或引號裡面斷）。文字不增刪，斷點的標點除外。"""
    s = message.strip("\n ")
    first, _, rest = s.partition("\n")
    if len(first) <= _WHOLE:
        return first.strip().rstrip("：。"), rest.strip("\n")

    def cut(i):
        return first[:i].strip(), "\n".join(x for x in (first[i + 1:].strip(), rest.strip("\n")) if x)
    depth = comma = 0
    for i, ch in enumerate(first[:_HEAD_MAX + 1]):
        if ch in "（「【(":
            depth += 1
        elif ch in "）」】)":
            depth = max(0, depth - 1)
        elif depth == 0 and (ch in "。；" and i >= 4 or ch == "：" and i >= 8):      # 冒號前太短（例如「盤中警示：」）看不出是哪件事
            return cut(comma if comma and i > _WHOLE else i)
        elif ch == "，" and depth == 0 and i >= 8 and not comma:
            comma = i
    if comma:
        return cut(comma)
    return (first.strip().rstrip("：。"), rest.strip("\n")) if len(first) <= _HEAD_MAX else ("", s)


def _lines(body: str) -> str:
    """整段沒換行的：有好幾句就一句一行；用分號串起來的改成一項一行。"""
    if "\n" in body:
        return body
    if "。" in body.rstrip("。）"):
        return re.sub(r"。(?=[^\n。）」])", "。\n", body) if len(body) > 40 else body
    if body.count("；") < 2:
        return body
    out, cur, depth = [], "", 0
    for ch in body:
        depth += (ch in "（「【(") - (ch in "）」】)")
        if ch == "；" and depth <= 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return "\n".join("• " + x for x in out + [cur.strip()] if x)


def _cut(s: str, room: int) -> str:
    """在行尾截斷，寫明還有內容。room 以跳脫後的長度計（最長 5 倍，保守以實際跳脫長度量）。"""
    if len(esc(s)) <= room:
        return s
    keep, n = [], len(_MORE)
    for ln in s.split("\n"):
        n += len(esc(ln)) + 1
        if n > room:
            break
        keep.append(ln)
    if not keep:                                  # 單一行就超長：逐字量到放得下為止
        n = len(_MORE)
        k = 0
        while k < len(s) and n + len(esc(s[k])) <= room:
            n += len(esc(s[k]))
            k += 1
        return s[:k] + _MORE
    return "\n".join(keep) + "\n" + _MORE


def _bold_labels(escaped: str) -> str:
    return _LABEL.sub(lambda m: f"{m[1]}<b>{m[2]}</b>：", escaped)


def fold(inner_html: str) -> str:
    """可展開的摺疊段落（Telegram 內建；內容已跳脫）。"""
    return f"<blockquote expandable>{inner_html}</blockquote>" if inner_html else ""


def alert(message: str, level: str = "info", clean=lambda s: s):
    """回傳 (HTML 版, 純文字版)。純文字版是 HTML 被拒收時的備援，內容相同。clean＝去符號函式。
    排版出錯時照原文送：版面不可以讓通知送不出去。"""
    try:
        return _alert(message, level, clean)
    except Exception:
        s = _cut(str(message), MAX - 100)
        return esc(s), s


def _alert(message: str, level: str, clean):
    msg = clean(str(message)) or str(message)
    lv, cat = LEVELS.get(level, "知會"), category(msg)
    head, body = split_head(msg)
    body = _cut(_lines(body), MAX - 900)
    page, label = _PAGE.get(cat, ("diag", "打開系統工具"))
    top = f"{lv}｜{cat}"
    tags = f"#{cat} #{lv}"
    ls = body.split("\n") if body else []
    if len(ls) > _FOLD_LINES or (len(body) > _FOLD_CHARS and len(ls) > _KEEP):
        shown, hidden = "\n".join(ls[:_KEEP]), "\n".join(ls[_KEEP:])
    else:
        shown, hidden = body, ""
    main = [f"<b>{top}</b>", f"<b>{esc(head)}</b>" if head else "", _bold_labels(esc(shown)), fold(_bold_labels(esc(hidden)))]
    stamp = f"發出 {_stamp()}"
    foot = "　".join(x for x in (tags, link(page, label), stamp) if x)
    return ("\n".join(x for x in main if x) + "\n\n" + foot,
            "\n".join(x for x in (top, head, body) if x) + "\n\n" + "　".join((tags, stamp)))
