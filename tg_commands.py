"""站主在 Telegram 私訊裡查系統狀態的唯讀指令（2026-12-31）。

- 只讀：只看資料庫與記憶體，整段在「不對外連線」模式下執行；沒有任何會改資料、下單、重跑工作的指令。
- 只給站主本人的私訊：呼叫端（telegram_bot.handle_update）先確認「站主對話、私訊、發訊人就是本人」才會進來。
- 不含下單台與券商資料、會員的自選股與個資、金鑰。輸出一律再遮蔽一次。
- 每則先寫結論，再列需要注意的，最後寫資料時間；讀不到就寫讀不到，不用舊的當新的。
"""
import logging
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import redact
from tg_layout import MAX, _MORE, base_url, esc, fold, link

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))
PER_MIN = 15
_hits = deque()

# 指令：（英文指令, 中文按鈕, 說明）
MENU = (
    ("status", "狀態", "系統現在正不正常"),
    ("market", "大盤", "最近一次大盤資料"),
    ("scan", "掃描", "最近幾次掃描結果"),
    ("signals", "訊號", "追蹤中的訊號"),
    ("sources", "來源", "連不上的來源、落後的資料"),
    ("jobs", "排程", "今天的關鍵排程"),
    ("alerts", "通知", "最近的系統通知"),
    ("check", "驗收", "系統標準的達成情形"),
    ("slippage", "滑價", "回報成交價的滑價統計"),
    ("help", "說明", "所有指令"),
)
_ALIAS = {**{c: c for c, _, _ in MENU}, **{z: c for c, z, _ in MENU}}
_ARG_FN = {"signals"}                                    # 只有這些指令接受選用參數；其餘維持單一 token


def _now() -> datetime:
    return datetime.now(TPE)


def _split(text: str):
    """文字 →（指令名稱, 參數）；不是指令回 ("", "")。
    接受 /status、/status@機器人名稱、狀態；第一個詞之後的都當參數（例如 /signals 2330、狀態 今天），
    多餘的參數讓各指令自行忽略，不再像以前多帶一個字就整句不匹配、靜默無回應。"""
    w = (text or "").strip().split()
    if not w:
        return "", ""
    k = w[0]
    if k.startswith("/"):
        k = k[1:].split("@", 1)[0].lower()
        name = k if k in {c for c, _, _ in MENU} else ""
    elif not k.isascii():
        name = _ALIAS.get(k, "")
    else:
        name = ""
    if not name:
        return "", ""
    arg = " ".join(w[1:]).strip()
    if arg and name not in _ARG_FN:                      # 不接受參數的指令多帶字就不匹配（維持既有「只認單一 token」的行為）
        return "", ""
    return name, arg


def name_of(text: str) -> str:
    """文字對應的指令名稱；不是指令回空字串。"""
    return _split(text)[0]


def parse(text: str):
    """文字對應的（指令名稱, 參數）。"""
    return _split(text)


def keyboard() -> dict:
    """輸入框下方的快速按鈕：點一下等於送出那兩個字。"""
    z = [m[1] for m in MENU]
    return {"keyboard": [[{"text": t} for t in z[i:i + 3]] for i in range(0, len(z), 3)], "resize_keyboard": True,
            "input_field_placeholder": "點按鈕或輸入指令"}


def bot_commands() -> list:
    return [{"command": c, "description": d} for c, _, d in MENU] + [{"command": "fill", "description": "回報實際成交價：/fill 代號 價格"}]


def _page(title: str, verdict: str, body, asof: str = "", page: str = "diag", label: str = "打開系統工具") -> str:
    if isinstance(body, str):
        body = [body] if body else []
    top = f"<b>{esc(title)}</b>\n<b>{esc(verdict)}</b>"
    foot = "\n".join(x for x in (f"資料時間 {esc(asof)}" if asof else "", link(page, label)) if x)
    room, keep = MAX - len(top) - len(foot) - 40, []
    for b in body:
        if len(b) + 2 > room:
            keep.append(_MORE)
            break
        keep.append(b)
        room -= len(b) + 2
    return "\n\n".join(x for x in (top, *keep, foot) if x)


def _hm(iso) -> str:
    """UTC 或帶時區的 ISO 時間 → 台北「12/31 18:34」；解析不了回空字串。"""
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(TPE).strftime("%m/%d %H:%M")
    except Exception:
        return ""


def _num(v, spec: str) -> str:
    return format(v, spec) if isinstance(v, (int, float)) and not isinstance(v, bool) else "—"


def _status() -> str:
    import app
    import ops_center
    v = ops_center.snapshot(app._ops_context)
    bad = [c for c in v["cards"] if c["state"] == "fail"]
    warn = [c for c in v["cards"] if c["state"] == "warn"]
    unk = [c for c in v["cards"] if c["state"] == "unk"]
    ok = [c for c in v["cards"] if c["state"] == "ok"]
    say = "、".join(x for x in (f"{len(bad)} 項異常" if bad else "", f"{len(warn)} 項注意" if warn else "",
                               f"{len(unk)} 項無法讀取" if unk else "") if x) or "沒有異常"

    def row(c, w):
        return f"<b>{w}｜{esc(c['title'])}</b>\n{esc(str(c.get('note') or '')[:220])}"
    body = [row(c, "異常") for c in bad] + [row(c, "注意") for c in warn] + [row(c, "無法讀取") for c in unk]
    if ok:
        body.append("正常：" + esc("、".join(c["title"] for c in ok)))
    return _page("系統狀態", say, body, str(v.get("at") or "")[:16] + ("（稍早的結果）" if v.get("stale") else ""))


def _market() -> str:
    import app
    import data_fetcher as df
    e = df._cache.get("market_overview")
    if not (isinstance(e, dict) and isinstance(e.get("data"), dict) and e["data"]):
        return _page("大盤", "目前沒有資料", "系統剛重新啟動或這段時間沒有更新，請稍後再查，或直接看網站。", "", "marketoverview", "打開市場總覽")
    m = app._market_for_display(e["data"])
    tw = (m.get("index") or {}).get("twii") or {}
    st = {"stop": "大盤重挫，系統不產生新訊號", "caution": "大盤偏弱", "normal": "大盤正常",
          "data_error": "大盤資料異常，暫停新訊號"}.get(m.get("market_status"), "—")
    p, c = tw.get("price"), tw.get("chg")
    f, mg = m.get("foreign") or {}, m.get("margin") or {}
    fn = f.get("net_buy_twd")
    rows = [f"加權指數　{_num(p, ',.2f')}　{_num(c, '+.2f')}{'%' if _num(c, '+.2f') != '—' else ''}"
            + (f"（{esc(tw['date'])}）" if tw.get("date") else ""),
            "外資　" + (f"{'買超' if fn >= 0 else '賣超'} {abs(fn) / 1e8:,.1f} 億" if isinstance(fn, (int, float)) else "—")
            + (f"（{esc(f['date'])}）" if f.get("date") else ""),
            f"融資餘額變化　{_num(mg.get('chg_pct'), '+.2f')}{'%' if _num(mg.get('chg_pct'), '+.2f') != '—' else ''}"
            + (f"（{esc(mg['date'])}）" if mg.get("date") else ""),
            f"市場情緒　{_num(m.get('sentiment_score'), 'g')}／100" + (f"（缺：{esc('、'.join(m['sentiment_missing']))}）" if m.get("sentiment_missing") else "")]
    at = datetime.fromtimestamp(float(e.get("ts") or 0), TPE).strftime("%m/%d %H:%M") if e.get("ts") else ""
    return _page("大盤", st, "\n".join(rows), at, "marketoverview", "打開市場總覽")


def _scan() -> str:
    from state_store import store
    st, rows = store.read_scan_history(5)
    if st != "ok":
        raise RuntimeError("掃描紀錄無法讀取")
    if not rows:
        return _page("掃描", "還沒有掃描紀錄", "", "", "signals", "打開今日訊號")
    r = rows[0]
    a = store.get_meta("last_scan_audit") or {}
    body = []
    if a.get("run_id") and a.get("run_id") == r.get("run_id"):
        body.append(f"檢查 {_num(a.get('examined'), ',d')} 檔，通過 {_num(a.get('passed'), ',d')} 檔\n"
                    f"資料日期 {esc(a.get('expected_bar_date') or '—')}，過期略過 {_num(a.get('stale_skipped'), 'd')} 檔")
    body.append("最近 5 次\n" + "\n".join(
        f"{esc(str(x.get('scan_date') or '')[5:16])}　{_num(x.get('scanned'), ',d')} 檔　訊號 {_num(x.get('signals_found'), 'd')}"
        + (f"　錯誤 {x['errors']}" if x.get("errors") else "") for x in rows))
    return _page("掃描", f"最近一次：訊號 {_num(r.get('signals_found'), 'd')} 檔，耗時 {_num(r.get('duration_min'), '.1f')} 分鐘", body,
                 str(a.get("date") or r.get("scan_date") or "")[:16], "signals", "打開今日訊號")


def _signals(arg: str = "") -> str:
    from state_store import store
    st, rows = store.read_pending_signals(200)
    if st != "ok":
        raise RuntimeError("訊號紀錄無法讀取")
    now = _now().strftime("%m/%d %H:%M")

    def one(s):
        side = "做多" if s.get("direction") == "buy" else "做空"
        return (f"<b>{esc(s.get('name') or '')}（{esc(s.get('code') or '')}）</b> {side}　{esc(_hm(s.get('generated_at'))[:5])} 訊號\n"
                f"進場 {_num(s.get('entry_price'), '.2f')}｜停損 {_num(s.get('stop_loss'), '.2f')}｜TP1 {_num(s.get('tp1'), '.2f')}")
    code = (arg or "").strip().upper().split(".")[0] if arg else ""
    if code:                                            # /signals 2330：只看這一檔
        hit = [s for s in rows if str(s.get("code") or "").upper() == code
               or str(s.get("ticker") or "").upper().split(".")[0] == code]
        if not hit:
            return _page("追蹤中的訊號", f"代號 {esc(code)} 目前沒有追蹤中的訊號",
                         "輸入 /signals（不帶代號）可看全部。", "", "positions", "打開持倉")
        body = ["\n".join(one(s) for s in hit[:20]),
                f"價位是規則計算結果，不含即時股價；查詢時間 {now}（台北）"]
        return _page(f"追蹤中的訊號（{esc(code)}）", f"{len(hit)} 檔", body, "", "positions", "打開持倉")
    if not rows:
        return _page("追蹤中的訊號", "目前沒有", "", "", "positions", "打開持倉")
    body = ["\n".join(one(s) for s in rows[:6])]
    if len(rows) > 6:
        body.append(fold("\n".join(one(s) for s in rows[6:26])))
    if len(rows) > 26:
        body.append(f"另有 {len(rows) - 26} 檔，請到網站看")
    body.append(f"價位是規則計算結果，不含即時股價；查詢時間 {now}（台北）")
    return _page("追蹤中的訊號", f"共 {len(rows)} 檔", body, "", "positions", "打開持倉")


def _sources() -> str:
    import freshness
    import source_health
    snap = source_health.snapshot()
    k = source_health.classify_down(snap)
    f = freshness.status()
    late = [i for i in f["items"] if i["status"] in ("late", "abnormal")]
    crit = k["crit"]
    lim = [r for r in snap["sources"] if r["state"] == "limited"]
    minor = k["off"] + k["opt"] + k["bak"] + k["sec"]
    say = "、".join(x for x in (f"{len(crit)} 個來源連不上" if crit else "", f"{len(late)} 項資料落後或異常" if late else "",
                               f"{len(lim)} 個來源被限流" if lim else "") if x) or "來源都連得上，資料沒有落後"
    if not snap["sources"] and not late:
        say = "這次啟動後還沒有對外抓取，資料沒有落後"
    body = []
    if crit:
        body.append("<b>連不上</b>\n" + "\n".join(f"• {esc(r['name'])}：{esc(str(r.get('last_err') or '')[:80])}" for r in crit[:8]))
    if late:
        body.append("<b>落後或異常</b>\n" + "\n".join(
            f"• {esc(i['name'])}：應有 {esc(i.get('expected') or '—')}，目前 {esc(i.get('date') or '沒有')}" for i in late[:10]))
    if lim:
        body.append("<b>被限流</b>\n" + "、".join(esc(r["name"]) for r in lim[:8]))
    if minor:
        body.append("不影響正式資料的中斷：" + "、".join(esc(r["name"]) for r in minor[:8]))
    if f.get("calendar") == "uncertain":
        body.append("休市表暫時無法讀取，部分資料的應有日期未知")
    return _page("資料來源", say, body, f["now"])


_JOB = {"done": "完成", "zero": "完成（沒有結果）", "running": "執行中", "pending": "還沒到時間", "late": "逾時", "missing": "沒有執行",
        "not_applicable": "休市不執行"}


def _jobs() -> str:
    import jobrun
    s = jobrun.status(ensure=False)
    if not s["db_ok"]:
        raise RuntimeError("排程紀錄無法讀取")
    bad = [j for j in s["jobs"] if j["state"] in ("late", "missing")]
    n = sum(j["state"] in ("done", "zero") for j in s["jobs"])
    say = "今天休市，關鍵排程不執行" if s["trading_day"] is False else (f"{len(bad)} 項有問題" if bad else f"已完成 {n}／{len(s['jobs'])} 項，沒有逾時")
    body = ["\n".join(f"{'<b>' if j in bad else ''}{esc(j['label'])}：{_JOB.get(j['state'], esc(j['state']))}{'</b>' if j in bad else ''}" for j in s["jobs"])]
    done = [t for t in s["tracked"] if t.get("result")]
    if done:
        body.append("\n".join(f"{esc(t['label'])}：{'完成' if t['result'] in ('ok', 'zero') else '執行中' if t['result'] == 'running' else '沒有完成'}" for t in done))
    age = jobrun.tick_age_min()
    body.append("排程器最近一次回報 " + (f"{age:.0f} 分鐘前" if isinstance(age, (int, float)) else "沒有紀錄"))
    return _page("今天的排程", say, body, _now().strftime("%Y-%m-%d %H:%M"))


def _alerts() -> str:
    import telegram_bot as tb
    from state_store import store
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    ev = [e for e in store.get_events(120) if e.get("kind") == "system" and str(e.get("ts") or "") >= since]
    if store.last_read_error_at and time.time() - store.last_read_error_at < 5:
        raise RuntimeError("通知紀錄無法讀取")
    if not ev:
        return _page("最近 24 小時的系統通知", "沒有", "")
    import tg_layout
    rows = []
    for e in ev[:12]:
        t = str(e.get("title") or "")
        lv = "需要處理" if "需要處理" in t or "警報" in t else "留意" if "留意" in t or "⚠" in t else "知會"
        body = tb.plain(e.get("body") or "")
        head = tg_layout.split_head(body)[0] or body.split("\n", 1)[0]
        rows.append(f"{_hm(e.get('ts'))}　{lv}｜{tg_layout.category(body)}\n{esc(head[:90])}")
    n = sum(r.split("　", 1)[1].startswith("需要處理") for r in rows)
    return _page("最近 24 小時的系統通知", f"{len(ev)} 則" + (f"，其中 {n} 則需要處理" if n else ""),
                 rows + ([f"只列最近 12 則，共 {len(ev)} 則"] if len(ev) > 12 else []))


def _check() -> str:
    import acceptance
    v = acceptance.view()
    zh = {"met": "達標", "missed": "未達標", "short": "紀錄不足", "none": "尚無資料", "unk": "無法讀取"}
    order = {"missed": 0, "unk": 1, "short": 2, "none": 3, "met": 4}
    rows = sorted((r for r in v["rows"] if r["key"] != "desk"), key=lambda r: order.get(r["status"], 2))      # 交易那一項不送到這裡
    miss = sum(r["status"] == "missed" for r in rows)
    return _page("驗收表", f"{sum(r['status'] == 'met' for r in rows)}／{len(rows)} 項達標" + (f"，{miss} 項未達標" if miss else ""),
                 "\n".join(f"{zh.get(r['status'], '—')}｜{esc(r['name'])}　{esc(r['value'])}（標準 {esc(r['target'])}）" for r in rows), v["at"])


def _slippage() -> str:
    from state_store import store
    s = store.get_slippage_stats()
    if store.last_read_error_at and time.time() - store.last_read_error_at < 5:
        raise RuntimeError("滑價統計無法讀取")
    n = s.get("count") or 0
    if not n:
        return _page("滑價統計", "還沒有回報資料", esc(s.get("note") or "用 /fill 代號 價格 回報實際成交價，累積後這裡會顯示統計。"),
                     "", "signals", "打開今日訊號")
    avg = s.get("avg_slippage_pct")
    say = f"{n} 筆回報，平均滑價 {avg:+.3f}%" if isinstance(avg, (int, float)) else f"{n} 筆回報"
    body = [f"平均 {_num(avg, '+.3f')}%｜最差 {_num(s.get('max_slippage_pct'), '+.3f')}%｜最好 {_num(s.get('min_slippage_pct'), '+.3f')}%",
            "正值＝實際成交比訊號參考價差，負值＝比參考價好。"]
    if s.get("note"):
        body.append(esc(s["note"]))
    body.append(f"查詢時間 {_now().strftime('%m/%d %H:%M')}（台北）")
    return _page("滑價統計", say, body, "", "signals", "打開今日訊號")


def _help() -> str:
    body = ["\n".join(f"<b>{z}</b> /{c}　{esc(d)}" for c, z, d in MENU if c != "help"),
            "<b>回報成交價</b>\n/fill 代號 價格，例如 /fill 2330 985.5；只輸入 /fill 看目前滑價統計",
            "<b>帶參數查詢</b>\n/signals 2330 只看某一檔；指令後面多打字不影響，會自動忽略",
            "這裡只能查看，不能下單、不能改設定。",
            "<b>怎麼整理通知</b>\n每則通知最後有標籤，點一下就只看同一類，例如 #資料來源、#需要處理。「知會」等級靜音送達，只有持倉、自選股、市場會響。"]
    if not base_url():
        body.append("（目前未設定網站連結 PUBLIC_BASE_URL，回覆裡的「打開…」連結會省略。）")
    return _page("可以用的指令", "點下方按鈕，或輸入中文、英文指令都可以", body, "", "overview", "打開網站")


_FN = {"status": _status, "market": _market, "scan": _scan, "signals": _signals, "sources": _sources, "jobs": _jobs,
       "alerts": _alerts, "check": _check, "slippage": _slippage, "help": _help}


def run(name: str, arg: str = "") -> str:
    """執行一個唯讀指令，回傳 HTML 文字。任何錯誤都回一句話，不帶錯誤原文。"""
    now = time.monotonic()
    while _hits and now - _hits[0] > 60:
        _hits.popleft()
    if len(_hits) >= PER_MIN:
        return "查詢太頻繁，請一分鐘後再試。"
    _hits.append(now)
    logger.info(f"tg_commands：{name}")                   # 只記指令名稱，不記參數、全文與對話編號
    try:
        import op_confirm
        if op_confirm.any_frozen():                  # 站主回報過「不是我」：查詢一起停用，直到解除凍結
            return "站主帳號目前凍結中，查詢指令已停用。解除方式請看凍結通知信。"
        from data_fetcher import no_network
        with no_network():
            return redact.text(_FN[name](arg) if name in _ARG_FN else _FN[name]())
    except Exception as e:
        logger.warning(f"tg_commands {name}: {type(e).__name__}")
        return _page(dict((c, z) for c, z, _ in MENU).get(name, name), "暫時無法讀取", "請稍後再試；網站上看得到詳細狀態。")
