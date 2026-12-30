"""12/31 會員資料欄位加密：資料庫裡看不到原文、開關可進可退、金鑰不見不會鎖住登入也不會蓋掉資料。"""
import json
import uuid

import pytest

import members
import records
import vault
from state_store import store

K1, K2 = "k" * 40, "z" * 40


@pytest.fixture
def me(monkeypatch):
    for k in ("DATA_KEY", "DATA_KEY_OLD", "DATA_ENC"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OWNER_SUBS", "999000111222")
    sub = "7" + str(uuid.uuid4().int)[:18]
    yield sub
    for k in ("DATA_KEY", "DATA_KEY_OLD", "DATA_ENC"):
        monkeypatch.delenv(k, raising=False)
    members.delete_member_data(sub)


def _on(mp, key=K1, old=""):
    mp.setenv("DATA_KEY", key), mp.setenv("DATA_ENC", "1"), mp.setenv("DATA_KEY_OLD", old)


def _raw(sub):
    with store._conn() as c:
        m = dict(c.execute("SELECT email, name FROM members WHERE sub=?", (sub,)).fetchone())
        r = c.execute("SELECT data, rev FROM member_records WHERE sub=?", (sub,)).fetchone()
    return m["email"], m["name"], *((r["data"], r["rev"]) if r else ("", 0))


def _write(sub, note="只有我看得到"):
    members.upsert_member(sub, "person@example.com", "測試人")
    with store._conn() as c:
        assert records.save(c, sub, "1001", 0, {"q": 5, "note": note}, members._now())[0] in ("ok", "conflict")


def _sweep():
    while vault.sweep()["done"]:
        pass


def test_off_means_nothing_changes(me):
    _write(me)
    e, n, d, _ = _raw(me)
    assert e == "person@example.com" and n == "測試人" and json.loads(d)["q"] == 5
    assert vault.sweep() == {"done": 0, "bad": 0, "left": 0} and vault.check()[0] == "ok"


def test_database_shows_only_ciphertext_and_owner_code_still_reads(me, monkeypatch):
    _on(monkeypatch)
    _write(me)
    e, n, d, _ = _raw(me)
    assert all(x.startswith("enc1:") for x in (e, n, d)) and "person" not in e + n + d
    m = members.get_member(me)
    assert (m["email"], m["name"]) == ("person@example.com", "測試人")
    with store._conn() as c:
        assert records.load(c, me, "1001")["note"] == "只有我看得到" and records.load_all(c, me)[0]["q"] == 5
    assert _raw(me)[0] != (members.upsert_member(me, "person@example.com", "測試人"), _raw(me)[0])[1], "同一個信箱每次密文都不同"


def test_old_rows_are_converted_and_can_go_back(me, monkeypatch):
    _write(me)
    rev = _raw(me)[3]
    _on(monkeypatch)
    _sweep()
    assert _raw(me)[2].startswith("enc1:") and _raw(me)[3] == rev, "換寫不可動到版本號，否則會員開著的頁面會存不進去"
    assert vault.check()[0] == "ok"
    monkeypatch.delenv("DATA_ENC")
    _sweep()
    assert _raw(me)[0] == "person@example.com" and json.loads(_raw(me)[2])["note"] == "只有我看得到"


def test_key_rotation(me, monkeypatch):
    _on(monkeypatch)
    _write(me)
    a = _raw(me)[2]
    _on(monkeypatch, K2, K1)
    assert members.get_member(me)["email"] == "person@example.com", "換金鑰的過渡期兩把都讀得到"
    _sweep()
    assert _raw(me)[2][:13] != a[:13]
    monkeypatch.delenv("DATA_KEY_OLD")
    assert members.get_member(me)["name"] == "測試人" and vault.check()[0] == "ok"


def test_lost_key_never_locks_out_and_never_overwrites(me, monkeypatch):
    _on(monkeypatch)
    _write(me)
    kept = _raw(me)[2]
    _on(monkeypatch, K2)
    assert members.get_member(me)["email"] == "" and vault.check()[0] == "fail"
    with store._conn() as c, pytest.raises(vault.Unreadable):
        records.load(c, me, "1001")
    assert vault.sweep()["bad"] >= 1 and _raw(me)[2] == kept, "解不開的原封不動"
    members.upsert_member(me, "person@example.com", "測試人")
    assert members.get_member(me)["email"] == "person@example.com", "重新登入就恢復"
    _on(monkeypatch, K1, K2)
    with store._conn() as c:
        assert records.load(c, me, "1001")["note"] == "只有我看得到", "放回金鑰就讀得到"


def test_half_set_config_keeps_login_working_and_reports(me, monkeypatch):
    monkeypatch.setenv("DATA_ENC", "1"), monkeypatch.setenv("DATA_KEY", "short")
    _write(me)
    assert _raw(me)[0] == "person@example.com" and vault.check()[0] == "fail" and vault.control()["status"] == "off"
    monkeypatch.setenv("DATA_KEY", K1), monkeypatch.delenv("OWNER_SUBS")
    assert not vault.on(), "站主帳號編號沒設定時不開：否則信箱解不開就認不出站主"


def test_ciphertext_cannot_move_between_people_or_columns(me, monkeypatch):
    _on(monkeypatch)
    x = vault.enc("members.email", me, "a@example.com")
    for col, who in (("members.name", me), ("members.email", "other")):
        with pytest.raises(vault.Unreadable):
            vault.dec(col, who, x)


def test_login_events_by_email_are_still_deleted(me, monkeypatch):
    _on(monkeypatch)
    _write(me)
    i = uuid.uuid4().hex
    with store._conn() as c:
        c.execute("INSERT INTO login_events (id, at, sub, email, ok, reason, ip_hash, ua) VALUES (?, ?, '', ?, 0, 'x', '', '')",
                  (i, members._now(), vault.enc("login_events.email", "", "person@example.com")))
    members.delete_member_data(me)
    with store._conn() as c:
        assert c.execute("SELECT id FROM login_events WHERE id=?", (i,)).fetchone() is None


def test_old_key_alone_still_reads(me, monkeypatch):
    """換金鑰換到一半、新金鑰不見或太短：舊金鑰還在就要讀得到，也不會拿舊的去加密。"""
    _on(monkeypatch)
    _write(me)
    for new in ("", "short"):
        _on(monkeypatch, new, K1)
        assert members.get_member(me)["email"] == "person@example.com" and not vault.on() and vault.check()[0] == "fail"
    monkeypatch.delenv("DATA_ENC")
    _sweep()
    assert _raw(me)[0] == "person@example.com", "只剩舊金鑰也能解回原樣"


def test_text_that_looks_like_ciphertext_is_kept_as_text(me, monkeypatch):
    t = "enc1:00000000:QUJD"
    raw = vault.enc("feedback.message", me, t)
    assert vault.dec("feedback.message", me, raw).strip() == t
    _on(monkeypatch)
    raw = vault.enc("feedback.message", me, t)
    assert raw != t and vault.dec("feedback.message", me, raw) == t
