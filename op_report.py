"""把已保存的證據整理成證據包（2026-12-27）：可直接列印的報告、時間軸、原始紀錄、來源追查、登記資料原文、請業者保存紀錄的草稿、雜湊值。

只排版，不查詢、不改證據。報告是單一 HTML 檔，不連外部資源；所有內容都先跳脫，瀏覽器字串這類由對方控制的文字不會變成程式。
"""
import csv
import hashlib
import io
import json
import logging
import zipfile
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Dict, List

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))
FILES = (("snapshot", "3-原始證據.json"), ("trace", "4-來源追查.json"), ("registry", "5-登記資料原文.json"))


def _t(ts) -> str:
    return datetime.fromtimestamp(int(ts), TPE).strftime("%Y-%m-%d %H:%M:%S") if ts else "—"


def _utc(ts) -> str:
    return datetime.fromtimestamp(int(ts), timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _join(v) -> str:
    return ("、".join(str(x) for x in v) if isinstance(v, (list, tuple)) else str(v if v is not None else "")) or "—"


def _reg(t: Dict) -> Dict:
    return t.get("公開登記資料") or {}


def guide(r: Dict, t: Dict) -> str:
    """信件內文：先講結論與下一步，細節在報告裡。"""
    reg, test = _reg(t), r["kind"] == "test"
    src = (t.get("每個 IP 的來源") or {}).get(t.get("來源 IP")) or {}
    steps = "\n".join(f"- {n}：{'完成' if ok else '失敗，請照下面第 1 步手動處理'}" for n, ok in json.loads(r["steps"] or "[]"))
    used, new = t.get("這次登入用過的功能"), [x["項目"] for x in t.get("和平常比對（近 30 天）") or [] if x["判讀"] == "以前沒有出現過"]
    wrote = [x for x in used if x["動作"] == "寫入" and x["成功"]] if isinstance(used, list) else []
    return (("【演練】這是你自己按的測試，帳號沒有凍結。\n\n" if test else "") +
            f"被回報的操作：{r['label']}\n時間：{_t(r['at'])}（台北時間）\n裝置：{r['dev_kind']}\n\n已經做的處理：\n{steps}\n\n"
            f"來源追查：\n- IP：{t.get('來源 IP', '—')}\n- 網路業者：{_join(reg.get('登記單位'))}（{reg.get('網路名稱', '—')}）\n"
            f"- 所屬網路：{_join((src.get('所屬網路') or {}).get('網路編號（ASN）'))}\n- 主機名稱：{_join((src.get('主機名稱') or {}).get('主機名稱'))}\n"
            f"- Tor 出口：{src.get('Tor 出口', '—')}\n- 國家或地區：{reg.get('國家或地區', '—')}\n"
            f"- 濫用回報信箱：{_join(reg.get('濫用回報信箱'))}\n- 查詢結果：{reg.get('結果', '—')}\n"
            f"- 同一個裝置之前出現過 {(t.get('同一個裝置') or {}).get('紀錄中出現次數（不含這一次）', '—')} 次，"
            f"同一個網段 {(t.get('同一個網段') or {}).get('紀錄中出現次數（不含這一次）', '—')} 次\n"
            f"- 和平常不同的地方：{_join(new) if new else '沒有，或紀錄不夠比較'}\n"
            f"- 這次登入寫入過的功能：{_join(sorted({x['功能'] for x in wrote})) if wrote else '沒有紀錄'}\n- {t.get('限制', '')}\n\n"
            "接下來請你做（照順序）：\n1. 到 https://myaccount.google.com/security 登出所有裝置、更換 Google 密碼、檢查兩步驟驗證。\n"
            "2. 登入 Render，更換 Render 密碼，並把 ADMIN_PASSWORD 換成新的。\n3. 確認安全後，在 Render 新增 OWNER_UNFREEZE，填一個新的字（6 個字以上，"
            "不能和凍結前一樣），存檔後重新用 Google 登入，帳號就解除凍結；成功後刪掉 OWNER_UNFREEZE。\n"
            "4. 要報案的話，盡快把整個壓縮檔原封不動交給警察局（可指定刑事警察局科技犯罪偵查單位），不要改檔案內容。「0-證據報告.html」可以直接列印。\n\n"
            "掃描、報告、通知和會員使用都不受凍結影響。")


def timeline(snap: Dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["時間（台北）", "來源", "內容", "裝置", "裝置代碼", "網段代碼", "登入代碼", "IP", "回覆或回應"])

    def cell(v):                             # 試算表會把 = + - @ 開頭當公式
        s = str(v if v is not None else "")
        return "'" + s if s[:1] in "=+-@\t\r" else s

    def rows(k):
        v = snap.get(k)
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
    lines = [(x["時間"], "重大操作與登入", x["操作"], x["裝置"], x["裝置代碼"], x["網段代碼"], (x.get("線索") or {}).get("登入代碼", ""), x.get("ip", ""), x["回覆"])
             for x in rows("重大操作與登入（30 天）")]
    lines += [(x.get("at"), "登入偵測", f"{x.get('via')} {x.get('level')}", x.get("kind"), x.get("dev"), x.get("net"), "", "", "") for x in rows("登入偵測")]
    lines += [(x["開始"], "使用足跡", f"{x['動作']} {x['功能']} {x['方法']} {x['路由']} × {x['次數']}（到 {x['最後']}）", "", x["裝置代碼"], x["網段代碼"], x["登入代碼"], x.get("ip", ""), x["回應"])
              for x in rows("使用足跡（30 天）")]
    au = snap.get("站主操作紀錄")
    lines += [(x["at"], "站主操作紀錄", f"{x['action']} {x['result']}", "", "", "", "", "", "") for x in (au.get("最近 500 筆") or [] if isinstance(au, dict) else [])]
    w.writerows([[cell(v) for v in x] for x in sorted(lines, key=lambda x: str(x[0]))])
    return buf.getvalue().encode("utf-8-sig")


_CSS = """body{font:15px/1.7 system-ui,"PingFang TC","Microsoft JhengHei",sans-serif;color:#1d1d1f;background:#fff;max-width:920px;margin:0 auto;padding:20px 16px 60px}
h1{font-size:24px;line-height:1.35;margin:0 0 4px}h2{font-size:18px;margin:32px 0 8px;padding-top:12px;border-top:2px solid #1d1d1f}h3{font-size:15px;margin:18px 0 4px}
p{margin:6px 0}.s{color:#555;font-size:13px}.w{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border:1px solid #cfcfd4;padding:6px 8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}th{background:#f3f3f5;font-weight:600}
table.g{min-width:660px}table.kv th{width:32%}.hot td{background:#fff3e0}ol,ul{padding-left:22px;margin:6px 0}
@media print{table.g{min-width:0}body{max-width:none;padding:0;font-size:12px}h2{break-after:avoid}tr{break-inside:avoid}}"""


def _kv(d: Dict) -> str:
    return "<div class='w'><table class='kv'>" + "".join(f"<tr><th>{escape(str(k))}</th><td>{escape(_join(v))}</td></tr>" for k, v in d.items()) + "</table></div>"


def _table(rows: List[Dict], cols, hot=None, empty="沒有紀錄") -> str:
    if not isinstance(rows, list):
        return f"<p>{escape(str(rows))}</p>"
    if not rows:
        return f"<p>{escape(empty)}</p>"
    return ("<div class='w'><table class='g'><tr>" + "".join(f"<th>{escape(c)}</th>" for c in cols) + "</tr>"
            + "".join(f"<tr{' class=hot' if hot and hot(x) else ''}>" + "".join(f"<td>{escape(_join(x.get(c)))}</td>" for c in cols) + "</tr>" for x in rows) + "</table></div>")


def html(r: Dict, snap: Dict, t: Dict, parts: Dict) -> str:
    test, ctx = r["kind"] == "test", t.get("當下的線索")
    ctx = ctx if isinstance(ctx, dict) else {}
    out = [f"<!doctype html><html lang='zh-Hant'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>證據報告</title><style>{_CSS}</style>",
           f"<h1>{'【演練】' if test else ''}帳號遭冒用證據報告</h1><p class='s'>Taiwan Signal 系統自動產生。時間除另外註明外都是台北時間。</p>"]

    def h(title, *body):
        out.append(f"<h2>{escape(title)}</h2>" + "".join(body))
    h("一、摘要", _kv({"被回報的操作": r["label"], "操作時間（台北）": _t(r["at"]), "操作時間（UTC）": _utc(r["at"]), "操作結果": "完成" if r["result"] == "ok" else "不確定（伺服器中途出錯）",
                     "站主回報「不是我」": _t(r["answered_at"]), "來源 IP": t.get("來源 IP"), "裝置": r["dev_kind"], "案件編號": r["id"]}),
      "<h3>已經做的處理</h3><ul>" + "".join(f"<li>{escape(n)}：{'完成' if ok else '失敗'}</li>" for n, ok in json.loads(r["steps"] or "[]")) + "</ul>")
    h("二、這次登入的經過", "<p class='s'>用登入代碼把同一次登入的操作串起來；沒有代碼的舊紀錄用裝置串。</p>",
      _table(t.get("這次登入的操作"), ("時間", "事情", "IP", "裝置", "編號"), lambda x: "被回報" in str(x.get("事情"))))
    h("三、這次登入用過哪些功能", "<p class='s'>「寫入」是改動資料或設定，排在前面。只記功能與次數，沒有記內容。12/27 之前沒有這項紀錄。</p>",
      _table(t.get("這次登入用過的功能"), ("動作", "功能", "路由", "成功", "被拒絕或失敗", "第一次", "最後一次"), lambda x: x.get("動作") == "寫入" and x.get("成功")))
    h("四、和平常比對", "<p class='s'>比對近 30 天、不屬於這次登入、也沒有被回報的紀錄。</p>",
      _table(t.get("和平常比對（近 30 天）"), ("項目", "這一次", "以前有紀錄", "以前一樣", "判讀"), lambda x: x.get("判讀") == "以前沒有出現過"))
    body = []
    for ip, d in (t.get("每個 IP 的來源") or {}).items():
        reg, net, host = d.get("公開登記資料") or {}, d.get("所屬網路") or {}, d.get("主機名稱") or {}
        flat = dict(reg)
        if net:
            flat.update({"所屬網路（ASN）": net.get("網路編號（ASN）") or net.get("結果"), "公告網段": net.get("公告網段")})
        if host:
            flat["主機名稱"] = host.get("主機名稱") if host.get("結果") == "查到" else host.get("結果")
        if d.get("Tor 出口"):
            flat["Tor 出口"] = d["Tor 出口"]
        body.append(f"<h3>{escape(ip or '沒有留下 IP')}</h3>" + _kv(flat))
    h("五、來源追查", f"<p class='s'>查詢時間 {escape(str(t.get('查詢時間', '—')))}。登記資料反映查詢當下的狀態。</p>", *body)
    h("六、當下的技術線索", _kv({**ctx, "瀏覽器字串": t.get("瀏覽器字串")}))
    want = [{"時間（台北）": x.get("時間"), "時間（UTC）": (x.get("線索") or {}).get("時間（UTC，毫秒）", "—"), "IP": x.get("IP"), "Cloudflare 編號": (x.get("線索") or {}).get("Cloudflare 請求編號（CF-Ray）", "—"),
             "主機商編號": (x.get("線索") or {}).get("主機商請求編號（Rndr-Id）", "—"), "事情": x.get("事情")} for x in (t.get("這次登入的操作") or [])]
    h("七、給警方調閱用", "<p>向網路業者調閱用「IP＋時間」；向主機商 Render 或 Cloudflare 調閱用「編號＋時間」。</p>",
      _table(want, ("時間（台北）", "時間（UTC）", "IP", "Cloudflare 編號", "主機商編號", "事情")),
      "<p>業者的連線紀錄只保存一段時間，越早報案越好。「6-請業者保存紀錄（草稿）.txt」可以先寄給上面的濫用回報信箱。</p>"
      "<p>無故入侵電腦、取得或變更電磁紀錄（刑法第 358～360 條）是告訴乃論，要在知道是誰做的那天起 6 個月內提出告訴。實際以警方與律師說明為準。</p>")
    h("八、還要你自己保存的證據", "<ol><li>Google 帳戶「安全性 → 你的裝置」與「最近的安全性活動」：整頁截圖，要看得到時間與地點。</li>"
      "<li>Google 寄來的登入警告信、這封證據包的原信：不要刪除。原信標頭有第三方的收信時間。</li>"
      "<li>Render 的 Logs 與 Events：把事發前後的內容存下來，保存天數有限。</li>"
      "<li>GitHub「Settings → Security log」：確認程式碼沒有被動過，並截圖。</li><li>可疑的簡訊、信件、連結或檔案：保留原件，不要點開。</li></ol>")
    h("九、證據怎麼保管", "<p>紀錄在按下「不是我」之後立刻存進只能新增、不能修改或刪除的資料表，每份附 SHA-256 與伺服器簽章。壓縮檔裡每個檔案的雜湊值在「7-檔案雜湊值.txt」。</p>",
      _table([{"內容": dict(FILES).get(k, k), "保存時間": p["at"], "SHA-256": p["sha256"]} for k, p in parts.items()], ("內容", "保存時間", "SHA-256")),
      f"<p class='s'>程式版本 {escape(str(snap.get('程式版本', '—')))}。交給警方前不要改檔名以外的任何內容，自己另外留一份。</p>")
    bad = [k for k, v in snap.items() if str(v).startswith("讀取失敗")]
    h("十、限制", f"<p>{escape(str(t.get('限制', '—')))}</p>", f"<p>這幾項當時沒有讀到：{escape(_join(bad))}</p>" if bad else "")
    return "".join(out) + "</html>"


def preserve_letter(r: Dict, t: Dict) -> str:
    reg = _reg(t)
    return (f"收件：{_join(reg.get('濫用回報信箱'))}\n主旨：請保存連線紀錄（疑似未經授權登入）／Request to preserve connection logs\n\n您好：\n\n"
            f"我是網站 Taiwan Signal 的管理者。我的管理帳號在下列時間遭人未經同意登入或操作，來源是貴公司的 IP。我準備向警方報案，"
            "請先保存這段時間的連線與使用者對應紀錄，避免逾期刪除，之後由警方依法調閱。這封信不要求提供使用者個人資料。\n\n"
            f"IP：{t.get('來源 IP', '—')}\n時間（台北，UTC+8）：{_t(r['at'])}\n時間（UTC）：{_utc(r['at'])}\n連線目的：taiwan-signal 網站，HTTPS（443）\n案件編號：{r['id']}\n\n"
            "Please preserve the connection and subscriber records for the IP address and time above. An unauthorised access to my administrator account came from this address. "
            "I am filing a police report; the records will be requested through legal process. I am not asking for personal data in this message.\n\n"
            "姓名：＿＿＿＿\n聯絡方式：＿＿＿＿\n報案單位與案號（有的話）：＿＿＿＿\n")


def build(r: Dict, parts: Dict[str, Dict]):
    """(檔名, 內容, 說明文字)。"""
    snap = json.loads(parts["snapshot"]["body"]) if "snapshot" in parts else {}
    t = json.loads(parts["trace"]["body"]) if "trace" in parts else {}
    files: Dict[str, bytes] = {}

    def add(name, fn):                       # 排版出錯不能讓原始證據寄不出去：那一份改放說明，其他照寄
        try:
            v = fn()
        except Exception as e:
            logger.error(f"op_report {name}: {type(e).__name__}")
            v = f"這份檔案整理失敗（{type(e).__name__}）。原始證據與來源追查不受影響，在同一個壓縮檔裡。"
        files[name] = v if isinstance(v, bytes) else v.encode("utf-8" if name.endswith(".html") else "utf-8-sig")
        return v
    add("0-證據報告.html", lambda: html(r, snap, t, parts))
    text = add("1-說明與下一步.txt", lambda: guide(r, t))
    add("2-時間軸.csv", lambda: timeline(snap))
    files.update({name: parts[k]["body"].encode() for k, name in FILES if k in parts})
    if r["kind"] != "test" and _reg(t).get("結果") == "查到":
        add("6-請業者保存紀錄（草稿）.txt", lambda: preserve_letter(r, t))
    files["7-檔案雜湊值.txt"] = ("SHA-256（檔案有沒有被改過，用這個比對）\n" + "\n".join(f"{hashlib.sha256(b).hexdigest()}  {n}" for n, b in files.items())
                            + "\n\n伺服器簽章（資料庫另存一份，只能新增不能改）\n"
                            + "\n".join(f"{p['part']}  {p['at']}  {p['sha256']}  {p['mac']}" for p in parts.values())).encode("utf-8-sig")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in files.items():
            z.writestr(n, b)
    return f"taiwan-signal-evidence-{datetime.fromtimestamp(int(r['at']), TPE):%Y%m%d-%H%M}.zip", out.getvalue(), text
