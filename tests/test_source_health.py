"""資料來源連線檢測（2026-10-11）：依主機彙總最近 N 次請求的成功率、延遲、狀態。"""
import pytest
import source_health as sh



@pytest.fixture(autouse=True)
def _each_failure_is_own_incident(monkeypatch):
    """12/05：通知門檻改為「6 小時內 ≥2 次失敗事件」，同一輪連續失敗算 1 次。這裡的測試是在模擬「跨多輪持續失敗」，
    瞬間連續呼叫 record() 會被併成 1 次事件，所以讓每次失敗各算一次事件。"""
    import source_health as _sh
    monkeypatch.setattr(_sh, "_INCIDENT_GAP_SEC", -1)

def _reset():
    sh._hosts.clear()


def test_records_and_rates():
    _reset()
    for _ in range(9):
        sh.record("https://openapi.twse.com.tw/v1/x", True, 120.0, 200)
    sh.record("https://openapi.twse.com.tw/v1/x", False, 5000.0, None, "timeout")
    snap = sh.snapshot()
    row = [r for r in snap["sources"] if r["host"] == "openapi.twse.com.tw"][0]
    assert row["attempts"] == 10
    assert row["success_rate"] == 90          # 9/10
    assert row["p50_ms"] is not None
    # 最後一次是失敗 → 至少 warn，且備註帶出錯誤
    assert row["state"] in ("warn", "down")
    assert row["last_err"]


def test_all_fail_is_down():
    _reset()
    for _ in range(4):
        sh.record("https://api.coingecko.com/x", False, 3000.0, None, "proxy 403")
    snap = sh.snapshot()
    row = snap["sources"][0]
    assert row["state"] == "down"
    assert row["success_rate"] == 0
    lvl, msg = sh.summary()
    assert lvl == "fail" and "連線異常" in msg


def test_all_ok_is_ok():
    _reset()
    for _ in range(5):
        sh.record("https://www.taifex.com.tw/x", True, 80.0, 200)
    snap = sh.snapshot()
    assert snap["sources"][0]["state"] == "ok"
    assert sh.summary()[0] == "ok"


def test_quota_limited_is_not_down():
    # FinMind 額度達上限（HTTP 402）：連線其實正常，應標 limited、健檢留意(warn)，不是異常(fail)
    _reset()
    for _ in range(5):
        sh.record("https://api.finmindtrade.com/api/v4/data", False, 300.0, 402, None)
    snap = sh.snapshot()
    row = snap["sources"][0]
    assert row["state"] == "limited"
    assert row["success_rate"] == 100           # 連得上（額度問題不算連線失敗）
    lvl, msg = sh.summary()
    assert lvl == "warn" and "額度" in msg and "連線異常" not in msg


def test_recovers_from_limited_to_ok():
    _reset()
    for _ in range(4):
        sh.record("https://api.finmindtrade.com/x", False, 200.0, 429, None)
    assert sh.snapshot()["sources"][0]["state"] == "limited"
    for _ in range(3):
        sh.record("https://api.finmindtrade.com/x", True, 150.0, 200)
    assert sh.snapshot()["sources"][0]["state"] == "ok"


def test_real_failure_still_down_even_with_past_quota():
    # 先額度上限，之後變成真正連不上（逾時）→ 要能回到 down，不被 limited 掩蓋
    _reset()
    sh.record("https://api.finmindtrade.com/x", False, 200.0, 402, None)
    for _ in range(3):
        sh.record("https://api.finmindtrade.com/x", False, 5000.0, None, "timeout")
    assert sh.snapshot()["sources"][0]["state"] == "down"


def test_localhost_ignored():
    _reset()
    sh.record("http://127.0.0.1:5000/api/x", True, 1.0, 200)
    assert sh.snapshot()["sources"] == []


def test_brief_error_classifies_without_host_details():
    """2026-12-03：通知只寫原因類別，不帶主機與連線細節。"""
    raw = ("HTTPSConnectionPool(host='mis.twse.com.tw', port=443): Read timed out. (read timeout=8)")
    out = sh.brief_error(raw)
    assert out.startswith("讀取逾時") and "mis.twse" not in out
    assert sh.brief_error("Expecting value: line 1 column 1 (char 0)").startswith("回應不是正常資料格式")
    assert sh.brief_error("('Connection aborted.', RemoteDisconnected('x'))").startswith("連線被對方中斷")
    assert sh.brief_error("HTTP status 503") == "對方回應錯誤（HTTP 503）"
    assert sh.brief_error(None) == "—"
    assert sh.brief_error("weird") == "連線錯誤"
    # 連線埠或主機字串裡的數字不可當成 HTTP 狀態碼（Codex 審查）
    assert sh.brief_error("HTTPSConnectionPool(host='x.invalid', port=443): Max retries exceeded") == "連線錯誤"
    assert sh.brief_error("503 Server Error: Service Unavailable for url") == "對方回應錯誤（HTTP 503）"
    assert sh.brief_error("狀態碼 404") == "對方回應錯誤（HTTP 404）"
    assert sh.brief_error("HTTP://503.example") == "連線錯誤"
    assert sh.brief_error("HTTP503") == "連線錯誤" and sh.brief_error("status503") == "連線錯誤"
    assert sh.brief_error("HTTP    503") == "對方回應錯誤（HTTP 503）"
    assert sh.brief_error("HTTP/1.1 503 Service Unavailable") == "對方回應錯誤（HTTP 503）"
    # 分隔 1～8 個空白（含換行）；9 個不算；後面接小數或數字的不是狀態碼
    assert sh.brief_error("HTTP 503") == sh.brief_error("HTTP\n503") == sh.brief_error("HTTP" + " " * 8 + "503") == "對方回應錯誤（HTTP 503）"
    assert sh.brief_error("HTTP" + " " * 9 + "503") == "連線錯誤"
    assert sh.brief_error("HTTP:503.5") == "連線錯誤" and sh.brief_error("HTTP 5034") == "連線錯誤"
    assert sh.brief_error("HTTP 503.") == "對方回應錯誤（HTTP 503）"
    assert sh.brief_error("503.504 Server Error") == "連線錯誤"            # 小數尾端不是另一個狀態碼
    # record() 記下的限流訊息保留「快取降級、非連線中斷」
    assert sh.brief_error("額度/頻率達上限（HTTP 429），已改用快取降級，非連線中斷").startswith("額度／頻率達上限")


def test_detail_lines_mark_intermittent():
    lines = sh._detail_lines([{"name": "證交所 MIS", "host": "example.invalid", "last_success_ago": 50,
                               "last_err": "Read timed out."}])
    assert "間歇失敗" in lines[0] and "讀取逾時" in lines[0] and "Read timed out" not in lines[0]


def test_detail_lines_not_intermittent_when_down():
    lines = sh._detail_lines([{"name": "證交所 MIS", "host": "example.invalid", "last_success_ago": 50,
                               "state": "down", "last_err": "Read timed out."}])
    assert "間歇失敗" not in lines[0]
