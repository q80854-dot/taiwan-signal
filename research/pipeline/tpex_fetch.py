"""櫃買中心官方逐日資料的共用抓取與驗證（2026-11-17，Codex 第 2 輪 I05、R05、R07）。
選表規則（資料契約）：以「表格標題完全相同」選表，不再用「列數最多」或「第一張表」。
  2026-11-17 實測（2026-11-13、2015-06-02）各端點標題與欄位數如 CONTRACT；欄位數不在已知集合時記 layout_new 供審查（不視為錯）。
驗證：stat＝ok、回應日期＝查詢日、有資料時表格日期（民國）＝查詢日、totalCount＝實際列數、恰好一張表符合標題。
狀態：validated（有資料）／empty_unresolved（全部表格皆 0 列，原樣保存；不等於確認無資料）／failed。
已完成＝檔案＋manifest ok＋SHA-256＋重新驗證通過（store.check_existing）；不合格者隔離後重抓。UA 固定、低頻。"""
import os, json, time, hashlib, datetime, urllib.request, urllib.error
import store, paths, tpex_ssl  # tpex_ssl：櫃買憑證與 Python 3.13+ 嚴格模式相容（仍完整驗證憑證）

UA = "taiwan-signal-research/1.0 (personal research; low rate)"
API = "https://www.tpex.org.tw/www/zh-tw/"
CONTRACT = {   # kind: (端點, 表格標題, 已知欄位數)
    "otc": ("afterTrading/otc?date={d}&type=EW&response=json", "上櫃股票每日收盤行情(不含定價)", {15, 17}),
    "fix": ("afterTrading/fixPricing?date={d}&response=json", "盤後定價行情", {12}),
    "odd": ("afterTrading/odd?date={d}&type=Daily&response=json", "盤後零股每日收盤行情", {10}),
    "block": ("blockTrade/quote?date={d}&response=json", "鉅額交易個股最新行情", {8}),
    "insti": ("insti/dailyTrade?type=Daily&sect=AL&date={d}&response=json", "三大法人買賣明細資訊", {16, 24}),
    "margin": ("margin/balance?date={d}&response=json", "上櫃股票融資融券餘額", {20}),
    "sbl": ("margin/sbl?date={d}&response=json", "信用額度總量管制餘額表", {15}),
}


# ---- 封鎖即停（F22，2026-11-17）：遇拒絕／驗證／限流，整批停止、寫停止紀錄；之後的執行（含每日排程）一律不送請求，
#      直到經 Codex 判定後由人工移除紀錄。不重試、不換端點、不換 UA。暫時性錯誤（5xx、逾時、連線中斷）仍照原規則重試。
GUARD = os.path.join(paths.DATA, "_guard", "tpex_blocked.json")
BLOCK_MARK = ("captcha", "驗證碼", "存取被拒", "access denied", "too many requests", "just a moment", "cf-challenge",
              "challenge-platform", "attention required", "request rejected")
MAX_CONSEC_FAIL = 3          # 連續 3 個請求（日）失敗即停止整批


class Blocked(Exception):
    """櫃買拒絕或驗證：呼叫端不得攔下重試。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tpex_ssl.CTX), _NoRedirect())


def guard_check():
    if os.path.exists(GUARD):
        raise Blocked(f"櫃買封鎖停止紀錄存在（{GUARD}），不送任何請求；須經判定後由人工移除")


def _trip(reason, url):
    os.makedirs(os.path.dirname(GUARD), exist_ok=True)
    with open(GUARD, "w", encoding="utf-8") as f:
        json.dump({"reason": reason, "url": url, "utc": datetime.datetime.now(datetime.timezone.utc).isoformat()}, f, ensure_ascii=False, indent=1)
    raise Blocked(f"{reason}：{url}（已寫停止紀錄 {GUARD}）")


def open_json(url, opener=None):
    """GET 一個櫃買 JSON 端點。拒絕／重新導向／驗證頁 → 寫停止紀錄並丟 Blocked；暫時性錯誤照常丟出例外由呼叫端重試。"""
    guard_check()
    try:
        with (opener or OPENER).open(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"}), timeout=60) as r:
            body = r.read(); hdr = getattr(r, "headers", None)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429) or 300 <= e.code < 400:
            _trip(f"HTTP {e.code}", url)
        raise
    if hdr is not None and "challenge" in str(hdr.get("cf-mitigated", "")).lower():
        _trip("回應標頭 cf-mitigated＝challenge", url)
    head = body[:4096].decode("utf-8", "replace").lstrip()
    if not head.startswith(("{", "[")):
        low = body.decode("utf-8", "replace").lower()
        if head.startswith("<") or any(m in low for m in BLOCK_MARK):
            _trip("JSON 端點回傳 HTML 或驗證內容", url)
    return body


def check(kind, d, body):
    """回傳 (錯誤或 None, 資訊 dict)。"""
    _, title, known = CONTRACT[kind]
    try:
        js = json.loads(body)
    except Exception:
        return "不是合法 JSON", {}
    tabs = js.get("tables") or []
    hit = [t for t in tabs if (t.get("title") or "").strip() == title]
    nonempty = [t for t in tabs if t.get("data")]
    info = {"stat": js.get("stat"), "resp_date": js.get("date"), "n_tables": len(tabs)}
    if js.get("stat") != "ok":
        return f"stat {js.get('stat')}", info
    if js.get("date") and js.get("date") != d.replace("-", ""):
        return f"resp date {js.get('date')}", info
    if len(hit) > 1:
        return f"{len(hit)} 張表標題相同，無法判定", info
    if not hit:
        if nonempty:
            return f"找不到標題「{title}」但有其他表有資料（{[t.get('title') for t in nonempty]}）", info
        info.update(rows=0); return None, info               # 全部表格皆空 → empty_unresolved
    t = hit[0]; n = len(t.get("data") or []); want = f"{int(d[:4]) - 1911}/{d[5:7]}/{d[8:]}"
    nf = len(t.get("fields") or [])
    info.update(rows=n, table_date=t.get("date"), total=t.get("totalCount"), title=t.get("title"), nfields=nf,
                layout_new=nf not in known or None, fields_sha=hashlib.sha256(json.dumps(t.get("fields"), ensure_ascii=False).encode()).hexdigest()[:12])
    if n and t.get("date") != want:
        return f"table date {t.get('date')} != {want}", info
    if t.get("totalCount") is not None and t.get("totalCount") != n:
        return f"totalCount {t.get('totalCount')} != {n}", info
    wrong = [i for i, r in enumerate(t.get("data") or []) if len(r) != nf]
    if wrong:
        return f"{len(wrong)} 列寬度 ≠ 欄位數 {nf}", info
    other = [x for x in nonempty if x is not t]
    if other:
        return f"標題表以外另有 {len(other)} 張表有資料（{[x.get('title') for x in other]}）", info
    return None, info


def fetch_day(raw, man, kind, d, pace):
    name = f"{kind}_{d}"
    st, why = store.check_existing(raw, name, man, lambda b: check(kind, d, b)[0])
    if st == "done":
        return None
    url = API + CONTRACT[kind][0].format(d=d.replace("-", "/"))
    rec = {"name": name, "kind": kind, "date": d, "url": url, "source": "TPEx official", "ok": False, "requeued_because": why}
    for i in range(4):
        try:
            body = open_json(url)
            err, info = check(kind, d, body)
            rec.update(info, sha256=hashlib.sha256(body).hexdigest(), fetched_utc=store.now_utc())
            if err:
                rec.update(state="failed", msg=err)
            else:
                store.write_raw(raw, name, body)
                # 未知版面：原始回應照存（ok），但狀態 layout_review，QC 不算已驗證可用（Codex 第 3 輪 #7）
                rec.update(ok=True, state=("layout_review" if info.get("layout_new") else "validated") if info.get("rows") else "empty_unresolved")
            break
        except Blocked:
            rec.update(state="blocked_stop"); man.append(rec)
            raise
        except Exception as e:
            rec.update(state="failed", msg=str(e)[:200]); time.sleep(pace * (3 + i * 3))
    man.append(rec)
    return rec


def run(raw, man, kinds_start, days, pace):
    """kinds_start：{kind: 起始日}。由新到舊；回傳失敗數。"""
    guard_check()                                            # 有封鎖停止紀錄 → 整批不執行
    todo = [(k, d) for d in reversed(days) for k, s in kinds_start.items() if d >= s]
    n = fail = consec = 0
    for k, d in todo:
        r = fetch_day(raw, man, k, d, pace)                  # Blocked 不攔，直接中止整批（結束碼非零）
        if r is None:
            continue
        n += 1; fail += not r["ok"]; consec = 0 if r["ok"] else consec + 1
        if not r["ok"] or n % 300 == 0:
            print(n, k, d, r["ok"], r.get("state"), r.get("rows"), r.get("msg") or "", flush=True)
        if consec >= MAX_CONSEC_FAIL:
            print(f"連續 {consec} 個請求失敗，停止整批（不寫封鎖紀錄；下次排程仍會再試）", flush=True)
            break
        time.sleep(pace)
    print(("ALL DONE" if not fail else "FINISHED WITH FAILURES"), "請求", n, "失敗", fail, flush=True)
    return fail
