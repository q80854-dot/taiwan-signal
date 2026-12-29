"""外洩攔截的快速比對（12/29）：結果必須和原本的完整比對逐字相同，漏一條就是資安問題。"""
import random
import re
import time

import protect


def _same(t):
    assert protect.has_sensitive(t) == bool(protect._SENSITIVE.search(t)), ascii(t)[:200]


def test_every_rule_has_its_plain_word():
    """規則改了、快速清單沒跟著改，這裡會失敗。"""
    rules = protect._SENSITIVE.pattern.replace("postgres(?:ql)?://", "postgres://|postgresql://").split("|")
    assert {re.sub(r"\\(.)", r"\1", x).lower() for x in rules} == set(protect._SENSITIVE_WORDS)


def test_same_answer_as_the_full_rule():
    rnd = random.Random(1229)
    fill = '測試 aZ09"{}:,/._=\\n營收'
    odd = {"s": "ſ", "i": "ıİ", "k": "\u212a"}
    for w in protect._SENSITIVE_WORDS:
        for _ in range(60):
            v = "".join(rnd.choice(c.upper() + c.lower() + odd.get(c, "") * (rnd.random() < .3)) for c in w)
            k = rnd.random()
            if k < .3:                                   # 少一個字、換一個字、中間插字：不該命中
                i = rnd.randrange(len(v))
                v = v[:i] + rnd.choice(["", "x", " "]) + v[i + 1:]
            pre, post = ("".join(rnd.choice(fill) for _ in range(rnd.randrange(30))) for _ in "ab")
            _same(pre + v + post)
            assert k < .3 or protect.has_sensitive(pre + w.upper() + post)


def test_every_character_that_matches_ignoring_case_is_covered():
    letters = sorted({c for w in protect._SENSITIVE_WORDS for c in w if c.isalpha()})
    rx = {c: re.compile(re.escape(c), re.IGNORECASE) for c in letters}
    for n in range(128, 0x3000):
        ch = chr(n)
        for c in letters:
            if rx[c].fullmatch(ch):
                assert ch.lower() == c or ch in protect._ODD_CASE, hex(n)


def test_large_clean_reply_is_much_faster():
    t = '{"code":"1101","name":"測試公司","yoy":12.34,"pe":15.2,"sector":"半導體業"},' * 8000

    def best(f):
        a = []
        for _ in range(5):
            s = time.perf_counter()
            f(t)
            a.append(time.perf_counter() - s)
        return min(a)
    assert not protect.has_sensitive(t) and best(protect.has_sensitive) * 4 < best(protect._SENSITIVE.search)
