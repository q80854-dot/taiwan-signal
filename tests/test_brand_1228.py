"""2026-12-28 新標誌：各處圖示同一組形狀，舊的「台」字與紅色走勢線不再出現。"""
import os
from urllib.parse import unquote
from xml.dom import minidom

import app as app_module
import brand
from tests._appsrc import dashboard_part

HTML = open(os.path.join(app_module.TEMPLATE_DIR, "dashboard.html"), encoding="utf-8").read()


def test_icons_share_one_shape():
    c = app_module.app.test_client()
    ico = c.get("/favicon.ico").get_data(as_text=True)
    assert ico == brand.icon_svg() and brand.MARK_SMALL[3] in ico
    minidom.parseString(ico)
    m = c.get("/manifest.webmanifest").get_json()
    src = m["icons"][0]["src"]
    assert "#" not in src and brand.MARK[3] in unquote(src)
    minidom.parseString(unquote(src.split(",", 1)[1]))
    png = [i for i in m["icons"] if i["type"] == "image/png"]
    assert {(i["sizes"], i["purpose"]) for i in png} == {(f"{n}x{n}", p) for n in (192, 512) for p in ("any", "maskable")}
    for i in png:
        r = c.get(i["src"])
        n = int(i["sizes"].split("x")[0])
        assert r.status_code == 200 and r.mimetype == "image/png" and int.from_bytes(r.data[16:20], "big") == n == int.from_bytes(r.data[20:24], "big")
    assert f'<link rel="icon" href="{brand.icon_data_uri()}">' in HTML


def test_pages_use_new_mark():
    for part in ("17-body-pages.html", "37-members-watchlist.js"):
        s = dashboard_part(part)
        assert 'class="ts-mark"' in s and brand.MARK[1] in s and brand.MARK[3] in s
    assert '>台</div>' not in HTML and "%23e5484d" not in HTML
