"""12/27 兩步驟驗證的畫面：QR 碼逐格正確、只送給站主、需要驗證時由視窗接手。"""
import hashlib
import json
import shutil
import subprocess

import pytest

import app as appmod
from tests._appsrc import dashboard_part

JS = dashboard_part("40h-stepup.js")


def _node(code):
    if not shutil.which("node"):
        pytest.skip("沒有 node")
    return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30, check=True).stdout)


def test_qr_matches_reference_encoder():
    """雜湊是同一段網址用 Python qrcode 套件（第 6 版、容錯 M、遮罩 0）產生的結果；錯一格就會不同。"""
    uri = "otpauth://totp/Taiwan%20Signal:admin?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Taiwan%20Signal"
    fn = JS[JS.index("function suQrMatrix"):JS.index("function suQr(")]
    m, n, long = _node(fn + f";console.log(JSON.stringify([suQrMatrix({json.dumps(uri)}).map(r=>r.join('')).join(''),"
                       "suQrMatrix('x'.repeat(106)).length,suQrMatrix('x'.repeat(107))]))")
    assert hashlib.sha256(m.encode()).hexdigest() == "50925e311cc40465078f3a944746722848f188c1b55c307ce1afa25b63dafdfb"
    assert n == 41 and long is None, "放不下就不畫，不畫出掃不出來的圖"


def test_secret_never_leaves_the_page():
    assert "http://" not in JS and "https://" not in JS, "QR 碼在瀏覽器裡畫，設定金鑰不送外部服務"
    assert "localStorage" not in JS and "sessionStorage" not in JS and "console." not in JS


def test_panel_is_owner_only():
    import assets
    html = open(appmod.app.root_path + "/templates/dashboard.html", encoding="utf-8").read()
    member = assets.strip_owner_only(html)
    assert 'id="sec-su"' in html and 'id="sec-su"' not in member and "#su-mask{" not in member


def test_export_links_go_through_the_dialog():
    page = dashboard_part("17a-body-pages-tools.html")
    assert page.count('href="/api/admin/shadow/export.csv') == 5
    assert 'a[href^="/api/admin/"][href*="export.csv"]' in JS and "stepup_required" in JS
