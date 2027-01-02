"""站主通知（2027-01-02）：排程代號換中文、白話原因、短時間多則合併、深夜靜音、網頁與備援信同一套標題。"""
import sys
from datetime import datetime, timedelta, timezone

import pytest

import notice_hold as nh
import notice_words as nw
import scheduled_jobs as sj
import telegram_bot as tb
import tg_layout as tl
from state_store import store


@pytest.fixture
def box(monkeypatch):
    """記下真的送出去的 Telegram 訊息與網頁通知；合併狀態從頭開始。"""
    sent, web, mails = [], [], []
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(tb, "_load_subscribers", lambda raw=False: {"admin": ["1"], "free": []})
    monkeypatch.setattr(tb, "send_message", lambda cid, text, **k: sent.append((text, k)) or True)
    monkeypatch.setattr(tb, "_email_alert", lambda s, b, guard=None: mails.append((s, b)) or True)
    monkeypatch.setattr(store, "add_event", lambda kind, title, body="", ticker="": web.append((title, body)) or True)
    monkeypatch.setattr(nh, "take", nh._take)
    nh._sent.clear()
    nh._done.clear()
    monkeypatch.setattr(nh, "_waiting", None)
    store.set_meta(nh.KEY, [])
    store.release_notice("notice_hold_send")
    yield sent, web, mails
    store.set_meta(nh.KEY, [])
    nh._sent.clear()


def _registered():
    sys.path.insert(0, "scripts")
    import schedule_table
    return [i for i, *_ in schedule_table.collect()]


def test_every_scheduled_job_has_a_chinese_name():
    missing = [i for i in _registered() if nw.job(i) == i]
    assert not missing, f"notice_words.JOBS 要補名稱：{missing}"


def test_names_used_in_failure_alerts_are_known():
    import glob
    import re
    names = set()
    for f in glob.glob("*.py"):
        names |= set(re.findall(r'_job_failed(?:_repeat)?\("([^"]+)"', open(f, encoding="utf-8").read()))
    assert len(names) > 60 and not [n for n in names if nw.job(n) == n]
    assert nw.job("job_warm_research_maps:融資融券") == "個股研究資料預先讀取（融資融券）"
    assert nw.job("沒聽過的") == "沒聽過的"


def test_failure_says_what_why_and_keeps_the_original():
    m = nw.failed("job_collect_inst", "ReadTimeout", "HTTPSConnectionPool <x>")
    assert m.startswith("排程工作「三大法人存檔」執行失敗\n原因：對方太久沒有回應\n")
    assert "ReadTimeout：HTTPSConnectionPool <x>" in m and "job_collect_inst" in m and tl.category(m) == "排程"
    assert "原因：" not in nw.failed("job_x", "WeirdThing", "y")            # 不認得就不猜


def test_a_burst_of_cautions_becomes_one_message(box):
    sent, web, _ = box
    for i in range(7):
        assert tb.send_alert(f"來源 {i} 連不上\n細節", "warning") is True
    assert len(sent) == 3 and len(web) == 7                                # 前 3 則立刻送；每一則都留在網頁通知
    tb.send_alert("資料庫無法寫入", "error")                                # 需要處理的不合併
    tb.send_alert("自選股停損觸及", "warning")                               # 持倉、自選股不合併
    assert len(sent) == 5
    out = []
    assert nh.flush(lambda m: out.append(m) or True) is False               # 還沒等滿
    later = datetime.now().timestamp() + nh.WAIT + 1
    assert nh.flush(lambda m: False, later) is False                        # 送不出去：留著
    store.release_notice("notice_hold_send")
    assert nh.flush(lambda m: out.append(m) or True, later) is True
    assert len(out) == 1 and "另有 4 則留意事項" in out[0] and all(f"來源 {i} 連不上" in out[0] for i in range(3, 7))
    store.release_notice("notice_hold_send")
    assert nh.flush(lambda m: out.append(m) or True, later) is False and len(out) == 1


def _fill(n, text="來源 {} 連不上"):
    for i in range(n):
        tb.send_alert(text.format(i) + "\n細節", "warning")


def _ready(now=None):
    store.release_notice("notice_hold_send")
    return datetime.now().timestamp() + nh.WAIT + 60


def test_a_full_queue_sends_instead_of_dropping(box):
    sent, web, _ = box
    _fill(nh.FREE + nh.KEEP + 5)
    assert len(sent) == nh.FREE + 5 and len(web) == nh.FREE + nh.KEEP + 5
    assert len(store.read_meta(nh.KEY)[1]) == nh.KEEP


def test_long_batches_are_split_and_nothing_is_cut(box):
    _fill(nh.FREE + 30, "來源 {} 連不上 " + "<&>" * 12)
    out = []
    assert nh.flush(lambda m: out.append(m) or len(out) < 2, _ready()) is True and len(out) == 2     # 第二則送不出去：停下，下次從那裡接
    out.pop()
    assert nh.flush(lambda m: out.append(m) or True, _ready()) is True and store.read_meta(nh.KEY)[1] == []
    assert len(out) > 1 and all("其餘請到網站查看" not in tl.alert(m, "warning")[0] and len(tl.alert(m, "warning")[0]) <= tl.MAX for m in out)
    assert all(any(f"來源 {i} 連不上 " in m for m in out) for i in range(nh.FREE, nh.FREE + 30))


def test_not_held_when_the_web_copy_cannot_be_saved(box, monkeypatch):
    sent, _, _ = box
    monkeypatch.setattr(store, "add_event", lambda *a, **k: False)
    _fill(6)
    assert len(sent) == 6 and store.read_meta(nh.KEY)[1] in ([], None)


def test_web_copy_is_written_once_when_holding_fails(box, monkeypatch):
    sent, web, _ = box
    monkeypatch.setattr(store, "set_meta", lambda *a, **k: False)
    _fill(6)
    assert len(sent) == 6 and len(web) == 6


def test_failed_cleanup_does_not_send_twice(box, monkeypatch):
    _fill(5)
    out, real = [], store.set_meta
    monkeypatch.setattr(store, "set_meta", lambda *a, **k: False)
    assert nh.flush(lambda m: out.append(m) or True, _ready()) is True
    assert nh.flush(lambda m: out.append(m) or True, _ready()) is False and len(out) == 1
    monkeypatch.setattr(store, "set_meta", real)
    nh.flush(lambda m: out.append(m) or True, _ready())
    assert len(out) == 1 and store.read_meta(nh.KEY)[1] == [] and not nh._done


def test_same_notice_arriving_while_sending_is_kept(box):
    _fill(5, "來源連不上")
    out = []
    assert nh.flush(lambda m: (out.append(m), _fill(1, "來源連不上"))[0] is None, _ready()) is True
    assert len(store.read_meta(nh.KEY)[1]) == 1


def test_other_admins_still_get_each_one(box, monkeypatch):
    sent, _, _ = box
    monkeypatch.setattr(tb, "_load_subscribers", lambda raw=False: {"admin": ["1", "2"], "free": []})
    _fill(6)
    assert len(sent) == 12


@pytest.mark.parametrize("jid", ["premarket_scan", "daily_scan", "consensus_fallback", "addon_scan", "final_bars", "premarket_report", "postmarket_report",
                                 "report_delivery_retry", "report_boot_catchup", "final_boot_catchup", "scan_boot_catchup", "scan_watchdog", "intraday_check", "member_price_alerts", "security_check", "vuln_watch", "op_confirm_sweep",
                                 "order_desk", "typhoon_watch", "member_notify", "release_origin", "unpushed_boot_check", "rescale_open_once"])
def test_important_jobs_are_never_held_or_silenced(monkeypatch, jid):
    monkeypatch.setattr(tl, "_hour", lambda: 2)
    for m in (nw.failed("job_" + jid, "ReadTimeout", "x"), f"排程工作「{nw.job(jid)}」錯過預定時間、這一輪沒有執行\n預定：—", f"排程工作「{nw.job(jid)}」上一輪還沒結束，這一輪被略過"):
        assert tl.category(m) not in nh.CATS and not tl.quiet(m, "warning"), (jid, tl.category(m))


def test_private_only_notices_are_never_held(box):
    sent, _, _ = box
    for i in range(6):
        tb.send_alert(f"來源 {i} 連不上", "warning", web_event=False, private=True)    # 網頁沒有留底的：一律立刻送
    assert len(sent) == 6


def test_database_trouble_sends_right_away(box, monkeypatch):
    sent, _, _ = box
    monkeypatch.setattr(store, "set_meta", lambda *a, **k: False)
    for i in range(5):
        tb.send_alert(f"來源 {i} 連不上", "warning")
    assert len(sent) == 5


@pytest.mark.parametrize("hour,msg,level,silent", [
    (2, "證交所來源連不上", "warning", True), (12, "證交所來源連不上", "warning", False), (23, "記憶體偏高", "warning", True),
    (2, "你的帳號有可疑登入", "warning", False), (2, "資料庫無法寫入", "error", False), (2, "盤中警示：測試股觸及停損", "warning", False),
    (12, "證交所來源已恢復", "info", True)])
def test_night_cautions_are_silent(monkeypatch, hour, msg, level, silent):
    monkeypatch.setattr(tl, "_hour", lambda: hour)
    assert tl.quiet(msg, level) is silent


def test_web_title_and_backup_mail_use_the_same_words(box, monkeypatch):
    sent, web, mails = box
    monkeypatch.setattr(tb, "send_message", lambda *a, **k: False)
    tb.send_alert("🚨 證交所來源連不上\n影響：今天的成交資料會晚一點", "error")
    assert web[0][0] == "需要處理｜資料來源"
    subject, body = mails[0]
    assert subject == "Taiwan Signal｜需要處理｜資料來源：證交所來源連不上" and "影響：今天的成交資料會晚一點" in body and "#" not in body


def test_schedule_times_are_taipei_and_short():
    assert sj._when(datetime(2027, 1, 4, 8, 30, tzinfo=timezone.utc)) == "01/04 16:30" and sj._when(None) == "—"
    assert sj._when(datetime(2027, 1, 4, 16, 30, tzinfo=timezone(timedelta(hours=8)))) == "01/04 16:30"


# ── 1/2 完整審查：沒有人收到的通知不能當成已通知 ─────────────────────────────

def test_old_delivery_mark_does_not_count_for_this_send(monkeypatch):
    """同樣內容很久以前送達過；這次登記後、送出前被重啟：不可以當成已送達。"""
    import time
    import state_store
    monkeypatch.setattr(tb, "TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setattr(tb, "_send_with_retry", lambda *a, **k: True)
    text = f"舊記號 {time.time()}"
    assert tb.send_message("1", text, outcome={})                       # 第一次送達，留下登記與「已收下」記號
    with store._conn() as c:                                             # 兩個記號都變成很久以前
        c.execute("UPDATE notice_log SET ts=ts-5000 WHERE k LIKE ?", ("%tg:1:%",))
    import hashlib
    key = "tg:1:" + hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()
    assert state_store.store.claim_notice(key, 600)                      # 這次只登記、還沒送出就被重啟
    out = {}
    assert tb.send_message("1", text, outcome=out) and out["unsure"] is True
    store.release_notice(key)
    out = {}
    assert tb.send_message("1", text, outcome=out) and "unsure" not in out
    out = {}
    assert tb.send_message("1", text, outcome=out) and out["unsure"] is False      # 這次真的送達過


def test_waiting_notices_left_by_another_instance_are_found(box):
    sent, *_ = box
    assert nh.flush(lambda m: sent.append(m) or True, now=1_000_000) is False      # 問過一次：沒有在等的
    store.set_meta(nh.KEY, [[1_000_010, "主機", "系統測試", "abc"]])                 # 更新版本時，舊的那邊之後才留下
    assert nh.flush(lambda m: sent.append(m) or True, now=1_000_100) is False
    assert nh.flush(lambda m: sent.append(m) or True, now=1_000_700) is True and "系統測試" in sent[-1]


def test_health_notice_nobody_received_is_sent_again(monkeypatch):
    import health
    old = store.get_meta(sj._HEALTH_WATCH_KEY)
    got, up = [], [False]
    monkeypatch.setattr(sj, "_notify_owner", lambda m, l="info", **k: got.append(l) or up[0])
    now = ["fail", [{"name": "資料庫", "status": "fail", "detail": "x"}, {"name": "法人", "status": "warn", "detail": "y"}]]
    monkeypatch.setattr(health, "run_health", lambda: {"verdict": now[0], "counts": {"fail": 1}, "sections": [{"title": "x", "items": now[1]}]})
    try:
        store.set_meta(sj._HEALTH_WATCH_KEY, None)
        sj._HEALTH_WATCH_LAST.clear()
        sj.job_health_watch()
        sj.job_health_watch()
        assert got == ["error", "warning"] * 2                            # 沒人收到：下一輪再送
        up[0] = True
        sj.job_health_watch()
        sj.job_health_watch()
        assert got == ["error", "warning"] * 3                            # 收到了才開始計時
        now[:], up[0], got[:] = ["ok", []], False, []
        sj.job_health_watch()
        assert store.get_meta(sj._HEALTH_WATCH_KEY)["verdict"] == "ok"
        up[0] = True
        sj.job_health_watch()
        sj.job_health_watch()
        assert got == ["info", "info"]                                    # 恢復通知沒收到會補一次，收到就停
    finally:
        store.set_meta(sj._HEALTH_WATCH_KEY, old)
        sj._HEALTH_WATCH_LAST.clear()
