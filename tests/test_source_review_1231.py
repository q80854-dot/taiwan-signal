"""非官方來源審查：只讀官方對帳結果下結論，不改資料、不自己停用（2026-12-31）。"""
import pytest

from crawler import proposals, review


@pytest.fixture
def box(monkeypatch):
    from state_store import store
    d = {}
    monkeypatch.setattr(store, "get_meta", lambda k, *a: d.get(k))
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", d[k]) if k in d else ("missing", None))
    monkeypatch.setattr(store, "set_meta", lambda k, v: d.__setitem__(k, v) or True)
    from crawler import validate
    monkeypatch.setattr(validate, "cross_results", lambda: {})
    monkeypatch.setattr(review, "KEEP_DAYS", 36500)
    return d


def days(*xs):
    return {f"2026-12-{i + 1:02d}": list(x) for i, x in enumerate(xs)}


@pytest.mark.parametrize("ds,want", [
    (days(), "few"), (days((1000, 0)), "few"), (days(*[(1000, 5)] * 5), "ok"), (days(*[(1000, 6)] * 5), "watch"),
    (days((100, 50), *[(100, 0)] * 9), "watch"),            # 只有一天出事：有疑問，不直接判不合格
    (days(*[(100, 3)] * 2), "bad")])
def test_verdicts(ds, want):
    assert review.judge(ds)["state"] == want


def test_collects_only_checked_results(box):
    import fallback_recon as fr
    box[review.SCAN_KEY] = {"day": "2026-12-30", "n": 1500, "bad": 3}
    box["last_scan_audit"] = {"date": "2026-12-30", "recon_checked": 9, "recon_fixed": 9}      # 換成官方值之後才比的，不可拿來審查 Yahoo
    box[fr.KEY] = [{"item": "foreign", "date": "2026-12-29", "status": "pass", "values": {"foreign": 1, "trust": 2}, "diffs": []},
                   {"item": "margin", "date": "2026-12-29", "status": "wait", "values": {"today": 1}},
                   {"item": "margin", "date": "2026-12-15", "status": "no_official", "values": {"today": 1}}]
    box[fr.KEY_BARS] = {"days": [{"date": "2026-12-28", "n": 12, "same": 9, "diff": 1, "wait": 2}]}
    assert review.collect() == {"yahoo_ohlcv": {"2026-12-30": [1500, 3]}, "finmind_foreign": {"2026-12-29": [2, 0]},
                                "finmind_bars": {"2026-12-28": [10, 1]}}                       # 等官方檔的、沒有官方檔的都不算比過


def test_same_day_is_not_counted_twice_and_failure_is_told_once(box):
    box[review.SCAN_KEY] = {"day": "2026-12-29", "n": 100, "bad": 5}
    assert review.run() is None and review.run() is None
    assert review.view()["rows"][0]["n"] == 100 and review.view()["rows"][0]["state"] == "watch"
    box[review.SCAN_KEY] = {"day": "2026-12-30", "n": 100, "bad": 5}
    msg = review.run()
    assert "不合格" in msg and "200 筆" in msg and "沒有自動停用" in msg
    assert review.run() is None


def test_unreadable_record_is_never_a_pass_nor_overwritten(box, monkeypatch):
    from state_store import store
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    monkeypatch.setattr(store, "set_meta", lambda *a: pytest.fail("不可覆蓋"))
    assert review.view() == {"error": True}
    with pytest.raises(RuntimeError):
        review.run()


def test_failed_source_becomes_a_proposal_for_the_owner(monkeypatch):
    monkeypatch.setattr(proposals, "_decisions", lambda: {})
    row = {"key": "finmind_bars", "name": "FinMind", "use": "個股日 K 備援", "basis": "官方", "days": 3, "n": 100, "bad": 9, "rate": 9.0}
    p = proposals.build([], rev={"rows": [dict(row, state="bad"), dict(row, key="x", state="watch")]})["open"]
    assert len(p) == 1 and p[0]["type_zh"] == "停用來源" and proposals.find(p[0]["id"], [], [], None, {"rows": [dict(row, state="bad")]})


def test_every_third_party_source_is_listed():
    from crawler import registry
    seen = {s["name"] for it in registry.ITEMS for s in it.get("sources") or [] if s.get("tier") == "third"}
    text = "".join(v[0] for v in review.SOURCES.values()) + "".join(u[0] for u in review.UNCHECKED)
    assert seen and all(n.replace("股市", "").strip() in text for n in seen), seen
