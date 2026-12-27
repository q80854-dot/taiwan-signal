"""12/27 總覽、市場總覽、排行榜改版：自選股挑變動最大的、隱藏舊區塊移除、條件篩選。"""
import json
import os
import re
import shutil
import subprocess

import pytest

from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DASH = os.path.join(ROOT, "templates", "dashboard")


def _seg(name):
    with open(os.path.join(DASH, name), encoding="utf-8") as f:
        return f.read()


def _all():
    return "".join(_seg(n) for n in sorted(os.listdir(DASH)))


def _node(js):
    if not shutil.which("node"):
        pytest.skip("no node")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _v5_helpers():
    return "\n".join(x for x in _seg("35-research-v5.js").split("\n")
                     if x.startswith(("const v5E=", "const v5Num=", "const v5F=", "const v5S=", "const v5C=", "const v5SP=", "const v5FP=")))


# ── 自選股：變動最大的在前 ──
def _pick(width, items):
    s = dashboard_part("41-overview.js")
    i = s.index("const v4oWlAbs=")
    fn = s[i:s.index("_v4o.wlN=v4oWlN();}", i) + len("_v4o.wlN=v4oWlN();}")]
    return _node(f"var window={{innerWidth:{width}}};const dropped=[];function lqDrop(a){{dropped.push(...a.map(x=>x.code));}}"
                 + _v5_helpers().replace("escH", "String") + "\nconst _v4o={wlFull:" + json.dumps(items) + "};\n" + fn
                 + "\nv4oWlPick();console.log(JSON.stringify(_v4o.wl.map(x=>x.code)));")


def test_watch_card_shows_biggest_movers_even_if_added_last():
    items = [{"code": f"90{i:02d}", "change_pct": 0.1 * i} for i in range(1, 12)] + [{"code": "9012", "change_pct": -9.0}]
    m, d = _pick(390, items), _pick(1360, items)
    assert m[0] == "9012" and len(m) == 5
    assert d[0] == "9012" and len(d) == 8


def test_watch_card_missing_change_goes_last_not_zero():
    items = [{"code": "A", "change_pct": None}, {"code": "B", "change_pct": 0}, {"code": "C", "change_pct": -0.5}]
    assert _pick(390, items) == ["C", "B", "A"]
