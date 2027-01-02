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
