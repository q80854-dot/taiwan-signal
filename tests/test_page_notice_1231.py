"""2026-12-31：網站更新後，開著的舊分頁要看得到「網站已更新」，但不自動重新載入。"""
import json
import re
import shutil
import subprocess

import pytest

from tests._appsrc import dashboard_part


def test_state_says_which_page_version_is_live():
    import app
    import assets
    r = app.app.test_client().get("/api/state")
    if r.status_code != 200:
        pytest.skip("測試環境沒有狀態資料")
    v = r.headers["X-Page"]
    assert v[0] in "om" and v[1:] == assets.page(owner=v[0] == "o")[1][:12]
    assert "X-Page" not in app.app.test_client().get("/healthz").headers


@pytest.mark.skipif(not shutil.which("node"), reason="沒有 node")
def test_notice_only_when_the_same_kind_of_page_changed():
    js = dashboard_part("30-core.js")
    fn = re.search(r"var _webV='',_webNo='';\nfunction pgVer.*?\n(?=/\*)", js, re.S).group(0)
    run = """let el=null;const jsA=v=>String(v).replace(/[^0-9A-Za-z._-]/g,'');
const document={getElementById:i=>i==='content'?{prepend:e=>{el=e}}:el,createElement:()=>({setAttribute(){},remove(){el=null}})};
""" + fn + """
const seen=[];const t=v=>{pgVer(v);seen.push(!!el)};
t('oA');t('oA');t('oB');t('oB');t('oA');      // 更新了才出現；換回原版就收起
t('oB');_webNo='oB';el=null;t('oB');t('oC');   // 按過「稍後」同一版不再出現，再更新一次才出現
t('mZ');t('mZ');t('mY');                      // 身分不同不算更新
console.log(JSON.stringify(seen));"""
    out = subprocess.run(["node", "-e", run], capture_output=True, text=True, timeout=20)
    assert json.loads(out.stdout) == [False, False, True, True, False, True, False, True, False, False, True], out.stderr
    assert "location.reload()" in fn and "setTimeout" not in fn      # 只有按了才重新載入
