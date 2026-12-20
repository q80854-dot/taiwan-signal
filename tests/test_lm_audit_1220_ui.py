"""2026-12-20 外部審查 M04／M05／M07 前端＋採用 API（離線）。

- M04：主要協定失敗或不可採用時，畫面仍顯示診斷，但不出現採用鍵（即使後端回了舊排名推薦）。
- M05：採用鍵帶 evaluation_id；API 缺 evaluation_id 回 400、評估過期回 409；前端遇 409 提示重新評估。
"""
import json
import re
import shutil
import subprocess
import time
import uuid

import pytest

from _appsrc import dashboard_part

NODE = shutil.which("node")
SRC = dashboard_part("39-learning-positions.js")


def _fn(name, nxt):
    i = SRC.index("async function " + name + "(")
    j = SRC.index(nxt, i)
    return SRC[i:j]


def _render(payload):
    js = ("const out={html:''};const document={getElementById:()=>out};"
          "const safe=s=>String(s==null?'':s).replace(/[&<>\"']/g,c=>'&#'+c.charCodeAt(0)+';');const esc2=safe;"
          "function lmFmt(v,u){return v===null||v===undefined?'—':v+(u||'');}"
          "Object.defineProperty(out,'innerHTML',{set(v){out.html=v;},get(){return out.html;}});"
          "async function lmCall(){return " + json.dumps(payload) + ";}\n"
          + _fn("lmChallengers", "async function lmPromote(") +
          "\nlmChallengers().then(()=>console.log(JSON.stringify({html:out.html})));")
    r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["html"]


_ENTRY = {"id": "features_only", "label": "只用特徵", "rank": 1, "dev_rank": 1, "dev_auc": 0.9,
          "dev_brier": 0.2, "dev_n_eval": 10, "holdout_auc": 0.8, "holdout_brier": 0.2, "n_features": 1}


def _m03_payload(promotable, block=None):
    return {"ok": True, "n": 500, "protocol_default": "m03_inner_dev_sealed_once", "gates_ok": True,
            "promotable": promotable, "block_reasons": block or [], "evaluation_id": "ev_abc123",
            "recommendation": {"promote": "features_only" if promotable else None, "reason": "r"},
            "entries": [_ENTRY], "dev_n": 400, "n_holdout": 100, "holdout_days": 10,
            "m03": {"ok": True, "selected_id": "features_only", "attempts": 3,
                    "disclosure": {"recorded": True, "n_versions": 2, "this_version_views": 1},
                    "holdout_note": "本輪只比較入選者與對照，這段資料過去已查看",
                    "sealed_once": {"selected": {"auc": 1.0, "brier": 0.1, "sel_net_r": 1, "sel_n": 50, "n_train": 380},
                                    "baseline_rule": None, "champion_same_batch": None}}}


@pytest.mark.skipif(not NODE, reason="需要 node")
def test_m04_fallback_hides_adopt_button_even_if_backend_recommends():
    """模擬舊後端：M03 不可用但仍回推薦 → 前端不給採用鍵，診斷表照常顯示。"""
    p = {"ok": True, "n": 800, "protocol_default": "legacy_holdout_ranked", "gates_ok": True,
         "recommendation": {"promote": "features_only", "reason": "舊排名推薦"}, "entries": [_ENTRY],
         "n_holdout": 160, "holdout_days": 24, "baseline_holdout_auc": 0.7, "m03": {"ok": False, "error": "boom"},
         "evaluation_id": "ev_x"}
    html = _render(p)
    assert "lmPromote(" not in html
    assert "只用特徵" in html and "0.8" in html                              # 診斷仍看得到


@pytest.mark.skipif(not NODE, reason="需要 node")
def test_m01_not_promotable_hides_button_and_lists_reasons():
    p = _m03_payload(False, ["規則基準比較失敗（注入）"])
    p["recommendation"]["promote"] = "features_only"                       # 就算推薦欄位有值也不給鍵
    html = _render(p)
    assert "lmPromote(" not in html and "規則基準比較失敗" in html


@pytest.mark.skipif(not NODE, reason="需要 node")
def test_m05_button_carries_evaluation_id():
    html = _render(_m03_payload(True))
    assert re.search(r"lmPromote\(&#39;features_only&#39;,&#39;ev_abc123&#39;\)|lmPromote\('features_only','ev_abc123'\)",
                     html.replace("\\'", "'"))


@pytest.mark.skipif(not NODE, reason="需要 node")
def test_m07_copy_says_viewed_before():
    html = _render(_m03_payload(True))
    assert "本輪只比較入選者與對照" in html and "這段資料過去已查看" in html
    assert "封存段只評一次" not in html and "一次性評估" not in html
    assert "2 個資料版本" in html


def test_m05_frontend_sends_evaluation_id_and_handles_409():
    body = _fn("lmPromote0", "async function lmExplain(")
    assert "evaluation_id" in body and "409" in body
    assert "_error" not in SRC


# ── 採用 API（站主；權限維持 owner_required＋admin_required＋X-TS） ──
@pytest.fixture()
def owner(monkeypatch):
    import app as app_module
    import members
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    c = app_module.app.test_client()
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, "owner-default@example.test", "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    return c


def test_m05_api_requires_evaluation_id(owner, monkeypatch):
    import learning_model
    monkeypatch.setattr(learning_model, "promote_champion", lambda *a, **k: pytest.fail("不該執行"))
    r = owner.post("/api/learning/promote", json={"config_id": "features_only"}, headers={"X-TS": "1"})
    assert r.status_code == 400


def test_m05_api_stale_is_409(owner, monkeypatch):
    import learning_model
    seen = {}

    def fake(cid, evaluation_id=None):
        seen.update(cid=cid, eid=evaluation_id)
        return {"ok": False, "code": "stale_evaluation", "reason": "資料已更新"}
    monkeypatch.setattr(learning_model, "promote_champion", fake)
    r = owner.post("/api/learning/promote", json={"config_id": "features_only", "evaluation_id": "ev_1"},
                   headers={"X-TS": "1"})
    assert r.status_code == 409 and seen == {"cid": "features_only", "eid": "ev_1"}
    r2 = owner.post("/api/learning/promote", json={"config_id": "features_only", "evaluation_id": "ev_1"})
    assert r2.status_code == 403                                           # 沒有 X-TS 照舊擋
