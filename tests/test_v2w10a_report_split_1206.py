"""2026-12-06 V2 Wave 1 W10a（TS-004；站主核准 OWNER-1206-W1／OD-1205-02a）：站主報告 Telegram 分段。

驗收（WAVE1_POC_PLAN W10a）：
(1) 每則（含標頭與結尾）以 Telegram 的 UTF-16 長度計 ≤ 3500，低於 4096 上限；
(2) 每則 HTML 字元參照完整（不會有 `&a` / `mp;` 這種被切斷的參照）；
(3) 去掉標頭、續號與結尾後，各則 unescape 接起來與去掉結尾空白的原文逐字相同（中間的換行、空白都保留）。
另外（第 1 輪審查補）：各則內容互不相同（send_message 會吞掉 10 分鐘內相同內容）、不會有只剩標頭的一則、
標頭／結尾過長直接拒絕、全空白報告不送也不佔發送權。
第 3 輪審查補：超長單一字素不超限、不留空首則／只有結尾的一則、天城文母音符號與 CRLF 不拆、
合法的字面文字（如段首 `amp;`）不誤判、續號到五位數時寧可在登記前拒絕。
反例：& < > 、中文、emoji、長網址、超長單段、純符號段落、重複段落、大量空行。
"""
import html
import re

import pytest

import scheduled_jobs as sj

HEAD = "📰 <b>盤後市場報告 2099-01-02</b>\n<i>規則版摘要</i>"
TAIL = "\n\n完整數據：taiwan-signal.onrender.com 每日報告頁"
_BROKEN = re.compile(r"&(?!(amp|lt|gt);)")
_CONT = re.compile(r"^（(.*?)續 (\d+)）\n")


def _check(raw, limit=None, head=HEAD, tail=TAIL, cont="", whole=True):
    limit = limit or sj._REPORT_PART_LIMIT     # 執行時才取，基準碼上也能收集（才看得到修正前失敗）
    parts = sj._split_report(head, raw, tail, limit, cont=cont)
    assert parts
    assert len(set(parts)) == len(parts), "各則內容必須不同，否則 send_message 會當成重複而略過"
    bodies = []
    for i, p in enumerate(parts):
        assert sj._tg_len(p) <= limit, sj._tg_len(p)
        assert not whole or not p.endswith("\u200d") and not re.match(r"^（[^）]*）\n[\u200d\u0300-\u036f\ufe0f\U0001F3FB-\U0001F3FF]", p), "一個字被切成兩半"
        if i == 0:
            assert p.startswith(head + "\n\n")
            body = p[len(head) + 2:]
        else:
            m = _CONT.match(p)
            assert m and m.group(1) == cont and int(m.group(2)) == i + 1, p[:30]
            body = p[m.end():]
        if i == len(parts) - 1:
            assert body.endswith(tail)
            body = body[:len(body) - len(tail)]
        assert not _BROKEN.search(body), "字元參照被切斷：" + body[:40] + "…" + body[-40:]
        assert body.strip() or not raw.strip(), "不得出現只有標頭／續號／結尾（或只有空行）、沒有內文的一則"
        bodies.append(body)
    # 逐則各自 unescape 再接起來：字元參照被切成兩則時這裡會不相等（也不會誤判字面文字 `amp;`）
    assert "".join(html.unescape(b) for b in bodies) == raw.rstrip()
    for a, b in zip(bodies, bodies[1:]):
        assert not (a.endswith("\r") and b.startswith("\n")), "CRLF 被拆開"
    if whole:   # 每則各自切字素，接起來必須與原文的字素序列相同 → 沒有字素跨兩則
        got = [c for b in bodies for c in sj._clusters(html.unescape(b))]
        assert got == sj._clusters(raw.rstrip()), "有字素被切成兩半"
    return parts


@pytest.mark.parametrize("raw", [
    "甲" * 3498 + "&b" + "乙" * 50,                          # 原本重現 TS-004 的輸入
    ("A&B<C>D " * 900),                                        # 大量需要 escape 的字元（escape 後長度膨脹）
    "&" * 5000,                                                # 全是 &（escape 後 5 倍長；切出的段落內容會重複）
    "📈台積電上漲 3%🚀\n" * 400,                               # emoji 與中文
    "🚀" * 4000,                                               # 全是 BMP 以外字元：UTF-16 長度是字數的 2 倍
    "https://example.com/" + "a" * 6000 + "?x=1&y=2",          # 超長網址
    "短段落\n\n\n空行之後\n" + "長" * 7200,                     # 空行與超長單段
    "<script>alert(1)</script>\n" * 300,                       # 標籤字元只當文字
    "x" * 3495 + "\n" * 30 + "y" * 3600,                       # 大量空行夾在長段落之間（空白必須保留）
    "同一段\n" * 2000,                                          # 重複段落
    "a" * 3496 + "\n" * 5 + "b" * 3490,                        # 空行在切點附近（第 2 輪審查：不得留下只有空行的一則）
    "a" * 3494 + "👨‍👩‍👧" + "é" * 3000 + "🇹🇼👍🏽" * 900,        # ZWJ 家庭 emoji、組合重音、國旗、膚色
    "結尾有空白\n\n\n   ",                                    # 結尾空白去掉
])
def test_split_meets_acceptance(raw):
    _check(raw)


def test_short_report_is_single_message_with_head_and_tail():
    parts = _check("今天大盤平盤。\n成交量持平。")
    assert len(parts) == 1


def test_split_boundary_exactly_at_limit():
    for n in range(3490, 3510):
        _check("x" * n)
        _check("&" * (n // 5))


def test_paragraph_kept_whole_when_it_fits_next_message():
    raw = "甲" * 3000 + "\n" + "乙" * 1000
    parts = _check(raw)
    assert len(parts) == 2 and "甲" not in parts[1] and "乙" not in parts[0]


def test_paragraph_that_exactly_fits_next_message_is_not_split():
    """第 2、3 輪審查：整段搬移的容量要用實際下一個續號計算（剛好放得下就不拆）。
    第 2 段含結尾換行剛好填滿第 2 則（UTF-16 長度恰等於上限），第 3 段另起一則。"""
    limit = sj._REPORT_PART_LIMIT
    cap = limit - sj._tg_len("（續 2）\n")
    raw = "甲" * 10 + "\n" + "乙" * (cap - 1) + "\n丙"
    parts = _check(raw)
    assert "乙" not in parts[0] and parts[1].count("乙") == cap - 1 and "丙" not in parts[1]
    assert sj._tg_len(parts[1]) == limit


def test_continuation_label_carries_report_identity():
    parts = _check("&" * 5000, cont="盤後規則版 2099-01-02｜")
    assert all(p.startswith("（盤後規則版 2099-01-02｜續 ") for p in parts[1:])


def test_first_long_paragraph_does_not_leave_header_alone():
    parts = _check("x" * 3497 + "\n" + "y" * 10)
    assert "x" in parts[0]


def test_literal_entity_like_text_is_not_misjudged():
    """第 3 輪審查：段首字面文字 `amp;`、`lt;` 是合法原文，切點落在它前面也不能被當成半個字元參照。"""
    for n in range(3480, 3500):
        _check("x" * n + "amp;lt;gt;" * 20)


@pytest.mark.parametrize("raw,limit", [
    ("e" + "\u0301" * 4096, None),                  # 一個字素就超過 4096 個 UTF-16 單位
    ("e" + "\u0301" * 33, 40),                      # 字素放不進首則（第 3 輪審查反例的長度）
    ("甲" + "👨‍👩‍👧" * 3 + "\u200d👦" * 2000, None),     # 超長 ZWJ 序列
])
def test_oversize_single_grapheme_never_exceeds_limit(raw, limit):
    """第 3 輪審查（高）：超過 limit 一半的單一字素退回逐碼點切，每則仍在上限內、內容可還原。"""
    if limit:
        parts = _check(raw, limit=limit, head="H" * 16, tail="T", whole=False)
    else:
        parts = _check(raw, whole=False)
    assert len(parts) >= 2


def test_no_header_only_first_or_tail_only_last_part():
    """第 3 輪審查（中）：head=H*16、tail=T、limit=40，34 單位的字素：不得留下只有標頭的首則或只有結尾的末則。"""
    parts = _check("e" + "\u0301" * 16 + "x" * 30, limit=40, head="H" * 16, tail="T")
    assert parts[0] != "H" * 16 + "\n\n" and not re.fullmatch(r"（續 \d+）\nT", parts[-1])
    for raw in ("x" * 21 + "y", "x" * 22, "a\n" + "b" * 20):
        parts = _check(raw, limit=40, head="H" * 16, tail="T")
        assert sj._tg_len(parts[0]) > 18 and len(parts[-1]) > len("（續 2）\nT")


@pytest.mark.parametrize("raw", [
    "प्रका" * 30 + "\r\n" + "किताब" * 30,        # 天城文：母音符號 U+093E 等是 Mc，不可拆
    ("第一行\r\n" * 40),                          # CRLF 不拆
    "甲" * 25 + "\r\n" + "乙" * 25,                 # 長段落裡逐字切時，切點不能落在 \r 與 \n 之間
    "1\ufe0f\u20e3" * 30,                          # keycap：Me 類記號
])
def test_spacing_marks_and_crlf_not_split(raw):
    for limit in range(30, 60):
        _check(raw, limit=limit, head="H", tail="T")


def test_five_digit_continuation_label_is_rejected_before_claim():
    """第 3 輪審查（低）：續號到五位數會多一個字，切段結果若有一則超限就丟 ValueError（呼叫端在登記前切段）。"""
    g = "👨‍👩‍👧\ufe0f"                                 # 9 個 UTF-16 單位
    assert sj._tg_len(g) == 9
    with pytest.raises(ValueError):
        sj._split_report("H", g * 10001, "", limit=18)


def test_small_limit_still_holds():
    for raw in ("&", "&&&&", "ab\n\ncd", "🚀🚀🚀"):
        _check(raw, limit=40, head="H", tail="T")


def test_head_or_tail_too_long_is_rejected():
    with pytest.raises(ValueError):
        sj._split_report("H" * 2000, "x", "")
    with pytest.raises(ValueError):
        sj._split_report("H", "x", "T" * 2000)
    with pytest.raises(ValueError):
        sj._split_report("H", "x", "T", limit=40, cont="很長的續號前綴" * 3)   # 續號本身塞不下


def _push_env(monkeypatch, claims):
    import telegram_bot
    from state_store import store
    sent = []
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "1", raising=False)
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "x", raising=False)
    monkeypatch.setattr(store, "claim_notice", lambda key, ttl: claims.append(key) or True)
    return telegram_bot, sent


def test_push_sends_each_part_unchanged(monkeypatch):
    """實際推播路徑：送出的每則就是切好的內容，沒有額外再 escape 或截斷。"""
    telegram_bot, sent = _push_env(monkeypatch, [])
    monkeypatch.setattr(telegram_bot, "send_message", lambda chat, t, *a, **k: sent.append(t) or True)
    made = []
    orig = getattr(sj, "_split_report", None)
    if orig:
        monkeypatch.setattr(sj, "_split_report", lambda *a, **k: made.extend(orig(*a, **k)) or list(made))
    raw = "甲" * 3498 + "&b" + "乙" * 50
    ok = sj._push_report_tg("postmarket", {"date": "2099-01-02", "narrative": raw, "narrative_source": "rule"})
    assert ok is True and len(sent) >= 2
    for t in sent:
        assert sj._tg_len(t) <= 3500 and not _BROKEN.search(t.split("</i>")[-1])
    assert sent == made, "送出的必須正是切好的各則，順序與內容都不變"


def test_push_repeated_content_is_not_swallowed_by_send_dedup(monkeypatch):
    """保留真正的 send_message（含 10 分鐘相同內容去重），只替換最底層傳輸：每一則都要真的送出。"""
    import telegram_bot
    from state_store import store
    _push_env(monkeypatch, [])
    seen = {}
    monkeypatch.setattr(store, "claim_notice", lambda key, ttl: seen.setdefault(key, 1) == 1 and seen.update({key: 2}) is None)
    monkeypatch.setattr(store, "release_notice", lambda key: seen.pop(key, None), raising=False)
    wire = []
    monkeypatch.setattr(telegram_bot, "_send_with_retry", lambda chat, text, *a, **k: wire.append(text) or True)
    made = []
    orig = sj._split_report
    monkeypatch.setattr(sj, "_split_report", lambda *a, **k: made.extend(orig(*a, **k)) or list(made))
    ok = sj._push_report_tg("postmarket", {"date": "2099-01-03", "narrative": "&" * 5000, "narrative_source": "rule"})
    assert ok is True and wire == made and len(made) >= 3
    assert html.unescape("".join(re.sub(r"^（續 \d+）\n", "", w) for w in wire[1:])).count("&") > 0


def test_push_two_versions_within_10_minutes_are_both_delivered(monkeypatch):
    """第 2 輪審查：規則版之後不到 10 分鐘送 AI 版，兩份的續段文字相同也不能被 send_message 去重吞掉。"""
    import telegram_bot
    from state_store import store
    _push_env(monkeypatch, [])
    seen = set()
    monkeypatch.setattr(store, "claim_notice", lambda key, ttl: not (key in seen or seen.add(key)))
    monkeypatch.setattr(store, "release_notice", lambda key: seen.discard(key), raising=False)
    wire = []
    monkeypatch.setattr(telegram_bot, "_send_with_retry", lambda chat, text, *a, **k: wire.append(text) or True)
    made = {}
    orig = sj._split_report
    cur = {}
    monkeypatch.setattr(sj, "_split_report", lambda *a, **k: made.setdefault(cur["src"], orig(*a, **k)))
    for src in ("rule", "ai"):
        cur["src"] = src
        assert sj._push_report_tg("postmarket", {"date": "2099-01-05", "narrative": "&" * 5000, "narrative_source": src})
    assert len(made["rule"]) >= 3 and len(made["ai"]) >= 3
    assert wire == made["rule"] + made["ai"], "兩個版本切出的每一則都要依序真的送出（第 3 輪審查）"


def test_push_split_failure_does_not_take_claim(monkeypatch):
    claims = []
    telegram_bot, sent = _push_env(monkeypatch, claims)
    monkeypatch.setattr(telegram_bot, "send_message", lambda chat, t, *a, **k: sent.append(t) or True)

    def boom(*a, **k):
        raise ValueError("x")
    monkeypatch.setattr(sj, "_split_report", boom, raising=False)
    assert sj._push_report_tg("postmarket", {"date": "2099-01-06", "narrative": "x", "narrative_source": "rule"}) is False
    assert claims == [] and sent == []


def test_push_blank_report_sends_nothing_and_keeps_claim(monkeypatch):
    claims = []
    telegram_bot, sent = _push_env(monkeypatch, claims)
    monkeypatch.setattr(telegram_bot, "send_message", lambda chat, t, *a, **k: sent.append(t) or True)
    for blank in ("", "   ", "\n\n\t"):
        assert sj._push_report_tg("postmarket", {"date": "2099-01-04", "narrative": blank, "narrative_source": "rule"}) is False
    assert sent == [] and claims == [], "全空白報告不送，也不能先佔掉當天的發送權"
