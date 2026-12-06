"""2026-12-06 Codex 第 5 輪：個股研究數值輔助函式實際執行（node）——缺值不變成 0、季別嚴格、同季衝突留空。"""
import json
import os
import re
import subprocess

SRC = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"),
           encoding="utf-8").read()


def _line(prefix):
    m = re.search(re.escape(prefix) + r"[^\n]*", SRC)
    assert m, prefix
    return m.group(0)


def _run(expr):
    js = "\n".join([_line("const v5Num="), _line("const v5QEnd="), _line("const v5PrevQ="),
                    re.search(r"const v5T4=[\s\S]*?return s;\};", SRC).group(0),
                    _line("const v5Pct=")]) + "\nconsole.log(JSON.stringify(" + expr + "));"
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_v5num_rejects_fake_numbers():
    assert _run("[v5Num([]),v5Num([1]),v5Num(' '),v5Num('NaN'),v5Num('1,000'),v5Num(true),v5Num(null),v5Num('2'),v5Num(' -3.5 '),v5Num(0),v5Num(Infinity),v5Num('1e3')]") \
        == [None, None, None, None, None, None, None, 2, -3.5, 0, None, 1000]


def test_v5pct_blank_is_missing():
    assert _run("[v5Pct(' ',2),v5Pct(1,0),v5Pct('1','4')]") == [None, None, 25]


def test_v5t4_strict_quarters_and_conflicts():
    q = "[{date:'2025-12-31',v:'2'},{date:'2026-03-31',v:2},{date:'2026-06-30',v:2},{date:'2026-09-30',v:2}]"
    assert _run(f"v5T4({q},x=>x.v)") == 8
    assert _run("v5T4([{date:'2026-03-31',v:2},{date:'2026-06-30',v:2},{date:'2026-09-30',v:2}],x=>x.v)") is None
    # 同一季兩列數值不同 → 無法判定 → 留空（不是取後到的那列）
    assert _run(f"v5T4({q}.concat([{{date:'2026-09-30',v:50}}]),x=>x.v)") is None
    # 非季末日期不採用（2026-09-01 不會冒充第三季）
    assert _run(f"v5T4({q}.concat([{{date:'2026-09-01',v:50}}]),x=>x.v)") == 8
    assert _run("v5T4([{date:'2025-12-31',v:''},{date:'2026-03-31',v:2},{date:'2026-06-30',v:2},{date:'2026-09-30',v:2}],x=>x.v)") is None
