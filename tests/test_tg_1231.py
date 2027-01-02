"""站主 Telegram：通知版面與唯讀查詢指令（2026-12-31）。"""
import html.parser
import re
import time

import pytest

import telegram_bot as tb
import tg_commands as tc
import tg_layout as tl

OWNER = "123456789"


def note(m, lv="warning"):
    return tl.alert(m, lv, tb.plain)


class _Tags(html.parser.HTMLParser):
    """Telegram 只收成對的標籤；沒關好就整則退回。"""
    def __init__(self):
        super().__init__()
        self.st = []

    def handle_starttag(self, tag, attrs):
        assert tag in ("b", "i", "a", "blockquote", "code"), tag
        self.st.append(tag)

    def handle_endtag(self, tag):
        assert self.st and self.st.pop() == tag, tag


def well_formed(s):
    assert len(s) <= tl.MAX, len(s)
    assert "・" not in s and "━" not in s
    p = _Tags()
    p.feed(s)
    p.close()
    assert not p.st, p.st
    return re.sub(r"<[^>]+>", "", s)


# ───────── 版面 ─────────

@pytest.mark.parametrize("msg,cat,head", [
    ("🛑 每日虧損熔斷：風控狀態讀不到，為安全起見已暫停新增訊號，直到恢復。（資料庫逾時）", "持倉", "每日虧損熔斷：風控狀態讀不到"),
    ("⚠️ 櫃買中心日行情連續 3 次失敗（12/31 15:10 起）\n影響：上櫃收盤會晚一點", "資料來源", "櫃買中心日行情連續 3 次失敗（12/31 15:10 起）"),
    ("排程工作「job_calendar」執行失敗\nTimeoutError：<x>", "排程", "排程工作「job_calendar」執行失敗"),
    ("🔐 站主帳號高風險登入（台灣，新裝置）：從沒看過的裝置；時間異常。是你就到資安風控按「是本人操作」。", "資安", "站主帳號高風險登入（台灣，新裝置）"),
    ("✅ 盤中警示：測試股A（1001）現價 55.10 已觸及 TP1 55.00\n可考慮依原計畫分批出場", "持倉", "盤中警示：測試股A（1001）現價 55.10 已觸及 TP1 55.00"),
    ("有新會員加入，目前 12／30 位。不認得的話，到「會員」頁停權。", "會員", "有新會員加入，目前 12／30 位"),
    ("🚨 盤後 16:30 掃描今天（2026-12-31）自動補跑後仍未完成，今日訊號、影子紀錄與結算可能不完整；請到維運中心確認", "掃描", "盤後 16:30 掃描今天（2026-12-31）自動補跑後仍未完成"),
    ("盤前報告（2026-12-31）推播途中超過推播期限：確認送達 1/3 則", "推播", None),
    ("⚠️ 記憶體處置無效：900→890 MB", "主機", None),
    ("完全不相干的一句話", "系統", "完全不相干的一句話"),
])
def test_category_and_headline(msg, cat, head):
    rich, text = note(msg)
    t = well_formed(rich)
    assert t.startswith(f"留意｜{cat}\n") and f"#{cat} #留意" in t and tl.category(tb.plain(msg)) == cat
    if head:
        assert t.split("\n")[1] == head
        assert text.split("\n")[1] == head


def test_words_are_never_dropped():
    """只排版：原文每個字（標點、空白除外）都還在。"""
    for m in ("⚠️ A 來源連續 3 次失敗；B 來源也失敗；C 來源正常；處置：等下一輪", "第一句。第二句，很長很長很長很長很長很長很長很長很長很長很長很長很長。第三句",
              "系統留意事項：\n" + "\n".join(f"• 第{i}項：說明{i}" for i in range(30)), "沒有任何標點" * 20):
        want = re.sub(r"[\W_]", "", tb.plain(m))
        for got in note(m):
            assert want in re.sub(r"[\W_]", "", well_formed(got) if got is note(m)[0] else got).replace("留意", "", 1) or all(
                ch in got for ch in want), m


def test_html_in_exceptions_is_escaped_and_long_text_is_cut_with_a_notice():
    rich, text = note("排程工作「x」執行失敗\n'<' not supported <urllib3.x> & more", "error")
    assert "&lt;urllib3.x&gt; &amp; more" in rich and "<urllib3.x>" in text
    for body in ("<&>" * 4000, "\n".join(f"第 {i} 行 <b>&" for i in range(900))):
        rich, text = note("排程工作「x」執行失敗\n" + body, "error")
        assert "其餘請到網站查看" in well_formed(rich) and len(text) <= tl.MAX
        assert "#排程 #需要處理" in rich                                 # 截斷不會把標籤切掉


def test_long_lists_fold_but_short_ones_do_not():
    assert "<blockquote expandable>" in note("系統留意事項\n" + "\n".join(f"• 第{i}項" for i in range(12)))[0]
    assert "<blockquote" not in note("系統留意事項\n• 一\n• 二")[0]


def test_info_is_silent_except_positions_and_watchlist():
    assert tl.quiet("重大訊息來源已恢復正常", "info") and not tl.quiet("重大訊息來源連續失敗", "warning")
    assert not tl.quiet("盤中警示：測試股A 已觸及 TP1", "info") and not tl.quiet("自選股重大訊息｜測試股A", "info")


def test_link_only_to_our_https_site(monkeypatch):
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    for bad in ("", "http://example.com", "https://example.com/\"><b>", "javascript:alert(1)"):
        monkeypatch.setenv("PUBLIC_BASE_URL", bad)
        assert "<a " not in note("A 來源失敗")[0], bad
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.com/")
    assert '<a href="https://example.com/#diag">打開系統工具</a>' in note("A 來源失敗")[0]


def test_layout_error_never_blocks_the_alert(monkeypatch):
    monkeypatch.setattr(tl, "category", lambda m: 1 / 0)
    assert note("資料庫 <無法> 連線") == ("資料庫 &lt;無法&gt; 連線", "資料庫 <無法> 連線")


def test_send_alert_uses_layout_and_silent_flag(monkeypatch):
    sent = []

    class R:
        status_code = 200
        text = ""

    monkeypatch.setattr(tb, "TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", OWNER)
    monkeypatch.setattr(tb.requests, "post", lambda url, json=None, **k: sent.append(json) or R())
    tag = str(time.time())
    assert tb.send_alert(f"重大訊息來源已恢復正常 {tag}", "info", web_event=False, private=True)
    assert tb.send_alert(f"重大訊息來源連續失敗 {tag}", "warning", web_event=False, private=True)
    assert sent[0]["disable_notification"] is True and "disable_notification" not in sent[1]
    assert sent[1]["text"].startswith("<b>留意｜資料來源</b>")


# ───────── 報告與訊號 ─────────

def _sig(i=1, **k):
    return {"ticker": f"100{i}.TW", "code": f"100{i}", "name": f"測試股<{i}>", "direction": "buy", "grade": "A", "score": 90 - i, "current_price": 50,
            "entry_zone_low": 49, "entry_zone_high": 50, "stop_loss": 47, "tp1": 55, "tp2": 58, "tp3": 60, "conditions_met": ["RSI<30"],
            "conditions_fail": ["外資賣超"], **k}


MKT = {"index": {"twii": {"price": 23000, "chg": 0.5, "chg_pt": 115}, "vix": {"price": 15}}, "foreign": {"net_buy_twd": 1.2e9},
       "sentiment_score": 60, "market_status": "normal"}


def _capture(monkeypatch):
    out = []
    monkeypatch.setattr(tb, "_load_subscribers", lambda *a, **k: {"free": [], "admin": [OWNER]})
    monkeypatch.setattr(tb, "send_message", lambda cid, m, **k: out.append(m) or True)
    monkeypatch.setattr(tb, "broadcast", lambda *a, **k: 0)
    return out


def test_reports_lead_with_the_conclusion_and_fit(monkeypatch):
    out = _capture(monkeypatch)
    tb.send_daily_report([_sig(i) for i in range(80)], MKT, {"scanned": 1900, "duration_min": 3.2})
    t = well_formed(out[0])
    assert "訊號 80 個" in t.split("\n")[1] and "其餘請到網站看" in t
    tb.send_daily_report([], MKT, {"scanned": 1900, "duration_min": 3.2})
    assert "訊號 0 個" in well_formed(out[1]) and "今日沒有觸發條件的個股" in out[1]
    from state_store import store
    monkeypatch.setattr(store, "get_pending_signals", lambda *a, **k: [_sig(i) for i in range(8)])
    tb.send_morning_brief(MKT, "K 線快取 10/10 檔更新", "📋 每日系統健檢（2026-12-31 08:40）\n整體：✅ 全部正常\n• a<b\n• c")
    t = well_formed(tb.plain(out[2]))
    assert t.split("\n")[1] == "大盤正常" and "另有 3 筆" in t and "整體：全部正常" in t and "a&lt;b" in t


def test_signal_card_escapes_conditions_and_keeps_gaps_visible():
    c = tb.format_signal_full(_sig(revenue_check="data_missing", inst_signal="外資 <買>"))
    well_formed(c)
    assert "RSI&lt;30" in c and "外資 &lt;買&gt;" in c
    assert c.index("月營收本次無法取得") < c.index("<blockquote")            # 缺資料的提醒不收進摺疊段落
    assert "倉位" in c and "倉位" not in tb.format_signal_public(_sig())


# ───────── 指令 ─────────

@pytest.fixture()
def hook(monkeypatch):
    """真的走 webhook；只擋最後的網路。"""
    import app as app_module
    posts = []

    class R:
        status_code = 200
        text = ""

    monkeypatch.setattr(app_module, "TELEGRAM_BOT_TOKEN", "t" * 20, raising=False)
    monkeypatch.setattr(tb, "TELEGRAM_BOT_TOKEN", "t" * 20)
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", OWNER)
    monkeypatch.setattr(tb.requests, "post", lambda url, json=None, **k: posts.append(json) or R())
    monkeypatch.setattr(tc, "_hits", type(tc._hits)())
    import jobrun
    jobrun.ensure_table()
    cl = app_module.app.test_client()
    sec = app_module._tg_webhook_secret()

    def say(text, chat=OWNER, sender=None, kind="private", key="message", head=sec, **extra):
        n = len(posts)
        m = {"chat": {"id": int(chat), "type": kind}, "from": {"id": int(sender or chat)}, "text": text, "date": int(time.time()), **extra}
        uid = extra.pop("update_id", None)
        m.pop("update_id", None)
        r = cl.post("/webhook/telegram", json={**({"update_id": uid} if uid else {}), key: m}, headers={"X-Telegram-Bot-Api-Secret-Token": head})
        say.code = r.status_code
        return posts[n:]
    return say


def test_every_command_answers_in_english_and_chinese(hook):
    for c, z, _ in tc.MENU:
        a, b = hook("/" + c), hook(z)
        assert len(a) == len(b) == 1, c                                    # 連問兩次、內容一樣也都有回覆
        for x in (a[0], b[0]):
            t = well_formed(x["text"])
            assert x["chat_id"] == OWNER and x["disable_notification"] is True and t.split("\n")[1].strip(), c
            assert "暫時無法讀取" not in t.split("\n")[1], (c, t)
        tc._hits.clear()
    assert "keyboard" in hook("/start")[0]["reply_markup"] and "keyboard" in hook("說明")[0]["reply_markup"]
    assert "keyboard" in hook("狀態")[0]["reply_markup"]       # 1/2：站主每則回覆都附上快速按鈕（持久式鍵盤）


def test_only_the_owner_in_private_gets_answers(hook):
    q = "/status"
    assert hook(q, chat="555") == [] and hook("狀態", chat="555") == []       # 陌生人
    assert hook(q, chat=OWNER, sender="555") == []                          # 別人在站主的對話
    assert hook(q, kind="group") == [] and hook(q, kind="channel") == []
    assert hook(q, forward_date=1) == [] and hook(q, forward_origin={"type": "user"}) == [] and hook(q, via_bot={"id": 1}) == []
    for k in ("edited_message", "channel_post", "callback_query", "inline_query"):
        assert hook(q, key=k) == [], k
    assert hook(q, head="wrong") == [] and hook.code == 403
    assert "成交價" in hook("/fill 2330 1", kind="group", chat="777")[0]["text"]
    assert len(hook("/help", chat="556")) == 1 and hook("/help", chat="556") == []      # 陌生人一天只回一次
    assert "只供站主使用" in hook("/start", chat="557")[0]["text"]


def test_frozen_owner_cannot_report_fill(hook, monkeypatch):
    import op_confirm
    monkeypatch.setattr(op_confirm, "any_frozen", lambda: True)
    assert "凍結" in hook("/fill 2330 985.5")[0]["text"]       # 站主回報過「不是我」：寫入類指令一併停用
    monkeypatch.setattr(op_confirm, "any_frozen", lambda: False)
    assert "用法" in hook("/fill 2330")[0]["text"]
    def _boom():                                              # fail-closed：凍結狀態讀不到（DB 出錯）時，寧可拒絕也不放行寫入
        raise RuntimeError("db down")
    monkeypatch.setattr(op_confirm, "any_frozen", _boom)
    assert "無法確認" in hook("/fill 2330 985.5")[0]["text"]


def test_resends_old_messages_and_floods(hook):
    uid = int(time.time() * 1000)
    assert len(hook("狀態", update_id=uid)) == 1 and hook("狀態", update_id=uid) == []
    assert hook("狀態", date=int(time.time()) - 600) == []
    tc._hits.clear()
    texts = [hook("說明")[0]["text"] for _ in range(tc.PER_MIN + 1)]
    assert "太頻繁" in texts[-1] and "太頻繁" not in texts[-2]


@pytest.mark.parametrize("t", ["/status now", "/status;drop", "狀態 2330", "status", "/" + "a" * 5000, "請幫我下單", "/buy 2330", "/scan@other extra"])
def test_anything_else_is_ignored(hook, t):
    assert hook(t) == []


def test_unreadable_database_says_so(hook, monkeypatch):
    from state_store import store
    monkeypatch.setattr(store, "read_pending_signals", lambda *a, **k: ("error", []))
    monkeypatch.setattr(store, "read_scan_history", lambda *a, **k: ("error", []))
    for z in ("訊號", "掃描"):
        t = hook(z)[0]["text"]
        assert "暫時無法讀取" in t and "RuntimeError" not in t and "目前沒有" not in t


def test_frozen_owner_account_stops_queries(hook):
    import op_confirm
    from state_store import store
    store.set_meta(op_confirm.FREEZE_META + "1", {"word": "x"})
    try:
        assert "凍結" in hook("狀態")[0]["text"]
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM meta WHERE key=?", (op_confirm.FREEZE_META + "1",))
    assert "凍結" not in hook("狀態")[0]["text"]


def test_queries_never_go_out_or_write(hook, monkeypatch):
    """查詢指令不對外連線、不改資料（去重登記除外）。"""
    import socket

    from state_store import store
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("查詢指令對外連線"))
    for n in ("set_meta", "add_event", "record_actual_fill", "save_scan_history"):
        monkeypatch.setattr(store, n, lambda *a, _n=n, **k: pytest.fail(f"查詢指令呼叫 {_n}"))
    for c, _, _ in tc.MENU:
        assert len(hook("/" + c)) == 1
    src = open(tc.__file__, encoding="utf-8").read()
    for bad in ("order_desk", "trading_bridge", "trading_auth", "members", "requests", "set_meta", "claim_notice", "fetch_"):
        assert bad not in src, bad


def test_command_menu_is_registered_only_for_the_owner_chat(monkeypatch):
    got = {}

    class R:
        status_code = 200

        def json(self):
            return {"ok": True}

    monkeypatch.setattr(tb, "TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", OWNER)
    monkeypatch.setattr(tb.requests, "post", lambda url, json=None, timeout=None: got.update(json, url=url) or R())
    assert tb.register_commands()
    assert got["scope"] == {"type": "chat", "chat_id": OWNER} and got["url"].endswith("/setMyCommands")
    for c in got["commands"]:
        assert re.fullmatch(r"[a-z0-9_]{1,32}", c["command"]) and 1 <= len(c["description"]) <= 256
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", "")
    assert not tb.register_commands()


# ───────── 1/2 快捷指令加強（總帳 283） ─────────

def test_signals_accepts_a_code_and_shows_query_time(hook, monkeypatch):
    from state_store import store
    rows = [{**_sig(1), "ticker": "1001.TW"}, {**_sig(2), "ticker": "1002.TW"}]
    monkeypatch.setattr(store, "read_pending_signals", lambda *a, **k: ("ok", rows))
    t = well_formed(hook("/signals 1001")[0]["text"])
    assert "（1001）" in t and "1002" not in t and "查詢時間" in t        # 只看指定代號、帶查詢時間
    t2 = well_formed(hook("/signals 9999")[0]["text"])
    assert "9999" in t2 and "沒有追蹤中的訊號" in t2                      # 查無此代號：明說，不回空
    assert well_formed(hook("訊號")[0]["text"]).count("查詢時間") == 1    # 全部列表也帶查詢時間


def test_extra_tokens_ignored_only_for_non_arg_commands(hook):
    assert hook("/status now") == [] and hook("狀態 2330") == []          # 不吃參數的指令：多帶字仍忽略
    assert len(hook("/signals 1001")) == 1                               # 吃參數的指令：正常回覆


def test_slippage_query_and_bare_fill(hook, monkeypatch):
    from state_store import store
    monkeypatch.setattr(store, "get_slippage_stats",
                        lambda: {"count": 12, "avg_slippage_pct": 0.123, "max_slippage_pct": 1.0, "min_slippage_pct": -0.5, "note": "樣本數<30前僅供觀察，不建議用來調整風控參數"})
    for q in ("/slippage", "滑價", "/fill"):                             # 指令、中文、只打 /fill 都回滑價統計
        t = well_formed(hook(q)[0]["text"])
        assert "12 筆" in t and "0.123" in t, q
    monkeypatch.setattr(store, "get_slippage_stats", lambda: {"count": 0, "avg_slippage_pct": None, "note": "尚無使用者回報的實際成交價資料"})
    assert "還沒有回報資料" in well_formed(hook("/slippage")[0]["text"])
