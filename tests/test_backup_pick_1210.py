"""2026-12-10 盤中補位改善（站主 12/10 核准「按照你建議做法來做」）。

12/10 開盤實測（60 檔、每 15 秒）：鉅亨有時間的列延遲中位數 60 秒、最大 279 秒，且約三成時間比上一輪還早；
Yahoo 延遲中位數 1 秒。改為：
1. 鉅亨、Yahoo 都有的代號挑成交時間較新的一家（不再固定鉅亨優先）；
2. 兩家都有的代號全部交叉核對，同一成交秒價格不同就兩邊都不收；
3. 備援的成交時間不得早於這一檔先前採用過的成交時間（MIS 或備援），否則不收。
"""
import realtime
from tests.test_cnyes_backup_1208 import TODAY, _cq_row, _env, _mis, _uni


def _y(q, **kw):
    """把一筆鉅亨格式的列當成 Yahoo 回的列（欄位相同，換來源標示）。"""
    return dict(q, source="Yahoo 股市（備援）", volume_shares=1000, **kw)


CODES = ("1101", "1102", "2330", "2317")


def _all_mis():
    return {c: _mis(c) for c in CODES}


def test_pick_fresher_unit():
    a = {"time": "10:59:00", "volume_lots": 100}
    assert realtime._pick_fresher(a, {"time": "10:59:50", "volume_lots": 90}) == "b"
    assert realtime._pick_fresher(a, {"time": "10:58:00", "volume_lots": 200}) == "a"
    assert realtime._pick_fresher(a, {"time": "10:59:00", "volume_lots": 120}) == "b"     # 同一秒：累計量較多＝較後面那筆
    assert realtime._pick_fresher(a, {"time": "10:59:00", "volume_lots": 100}) == "a"     # 完全相同：維持鉅亨
    assert realtime._pick_fresher({"time": None}, {"time": "10:59:00"}) == "b"
    assert realtime._pick_fresher({"time": "10:59:00"}, {"time": "bad"}) == "a"


def test_yahoo_newer_replaces_cnyes(monkeypatch):
    mis = {"2330": _mis("2330"), "2317": _mis("2317")}
    cn = {"1101": _cq_row("1101", t="10:59:00"), "1102": _cq_row("1102", t="10:59:40")}
    yh = {"1101": _y(_cq_row("1101", price=24.4, t="10:59:50")), "1102": _y(_cq_row("1102", price=24.3, t="10:59:10"))}
    called = _env(monkeypatch, 11 * 60, mis, cn, yh)
    snap = realtime.snapshot(_uni(CODES))
    assert called["yahoo"] == ["1101", "1102"]                      # 鉅亨已補到的也問 Yahoo
    assert set(snap["quotes_yahoo"]) == {"1101"} and snap["quotes_yahoo"]["1101"][0] == 24.4
    assert set(snap["quotes_cnyes"]) == {"1102"} and snap["quotes_cnyes"]["1102"][0] == 24.35   # 鉅亨較新就留鉅亨
    pk = snap["backup_check"]["pick"]
    assert pk == {"both": 2, "yahoo_newer": 1}
    assert snap["backup_check"]["cnyes"]["used"] == 1


def test_same_second_conflict_drops_both(monkeypatch):
    mis = {"2330": _mis("2330"), "2317": _mis("2317")}
    cn = {"1101": _cq_row("1101", t="10:59:00"), "1102": _cq_row("1102", t="10:59:00")}
    yh = {"1101": _y(_cq_row("1101", price=24.4, t="10:59:00")),   # 同一秒、同量、價格不同：不知道誰對
          "1102": _y(_cq_row("1102", t="10:59:00"))}
    _env(monkeypatch, 11 * 60, mis, cn, yh)
    snap = realtime.snapshot(_uni(CODES))
    assert "1101" not in snap["quotes_cnyes"] and "1101" not in snap["quotes_yahoo"]
    assert "1102" in snap["quotes_cnyes"] and "1102" not in snap["quotes_yahoo"]
    assert snap["backup_check"]["consensus"]["conf"] == ["1101"]


def test_flag_off_keeps_old_order(monkeypatch):
    monkeypatch.setenv("BACKUP_FRESH_PICK", "0")
    mis = {"2330": _mis("2330"), "2317": _mis("2317")}
    cn = {"1101": _cq_row("1101", t="10:59:00")}
    yh = {"1101": _y(_cq_row("1101", price=24.4, t="10:59:50")), "1102": _y(_cq_row("1102"))}
    called = _env(monkeypatch, 11 * 60, mis, cn, yh)
    snap = realtime.snapshot(_uni(CODES))
    assert "1102" in called["yahoo"]                                # 1101 只當抽樣核對（MIS 可比不足），不拿來挑新舊
    assert set(snap["quotes_cnyes"]) == {"1101"} and set(snap["quotes_yahoo"]) == {"1102"}
    assert "pick" not in snap["backup_check"]


def test_backup_older_than_last_seen_is_dropped(monkeypatch):
    _env(monkeypatch, 11 * 60, _all_mis(), {})                      # 第一輪：MIS 全部有，記下 11:00:00
    realtime.snapshot(_uni(CODES))
    assert realtime._last_tick["day"] == TODAY and realtime._last_tick["sec"]["2330"] == 11 * 3600
    mis = {"1101": _mis("1101"), "1102": _mis("1102")}
    cn = {"2330": _cq_row("2330", t="10:58:00"), "2317": _cq_row("2317", t="11:00:00")}
    _env(monkeypatch, 11 * 60 + 5, mis, cn)                         # 第二輪：MIS 缺 2330／2317，鉅亨 2330 比上一輪舊
    snap = realtime.snapshot(_uni(CODES))
    assert set(snap["quotes_cnyes"]) == {"2317"}                    # 時間相同（同一筆成交）照收
    assert snap["backup_check"]["rewind"] == {"cnyes": 1}
    assert snap["backup_check"]["cnyes"]["used"] == 1


def test_backup_time_is_remembered_and_day_change_resets(monkeypatch):
    mis = {"2330": _mis("2330"), "2317": _mis("2317")}
    _env(monkeypatch, 11 * 60, mis, {"1101": _cq_row("1101", t="10:59:30")})
    realtime.snapshot(_uni(CODES))
    assert realtime._last_tick["sec"]["1101"] == 10 * 3600 + 59 * 60 + 30
    realtime._remember_ticks(TODAY, {"1101": {"date": TODAY, "time": "10:00:00"}})
    assert realtime._last_tick["sec"]["1101"] == 10 * 3600 + 59 * 60 + 30   # 只往後推
    realtime._remember_ticks("2026-12-09", {"1101": {"date": "2026-12-09", "time": "09:01:00"}})
    assert realtime._last_tick == {"day": "2026-12-09", "sec": {"1101": 9 * 3600 + 60}}
    kept, n = realtime._drop_rewind({"1101": {"time": "09:00:30"}}, TODAY)   # 不同天的紀錄不拿來比
    assert n == 0 and "1101" in kept


def test_not_today_or_bad_time_not_remembered():
    realtime._remember_ticks(TODAY, {"1101": {"date": "2026-12-05", "time": "13:30:00"},
                                     "1102": {"date": TODAY, "time": "25:00:00"}, "2330": None})
    assert realtime._last_tick == {"day": TODAY, "sec": {}}
