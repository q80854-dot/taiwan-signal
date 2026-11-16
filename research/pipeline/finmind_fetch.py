"""FinMind 請求與驗證式存檔（fm_more、fm_gap、universe 共用；2026-11-17）。
金鑰：雲端由代理注入；電腦上用環境變數 FINMIND_TOKEN（finmind_auth.py）。每次請求間隔 1 秒；402 等 15 分鐘（HTTP 與 JSON 兩種路徑）。"""
import json, time, hashlib, urllib.request, urllib.error
import finmind_auth, store

API = "https://api.finmindtrade.com/api/v4/data?dataset={ds}"
PACE = 1.0


def fetch(url):
    d, body = {}, b""
    for i in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=finmind_auth.headers()), timeout=180) as r:
                body = r.read()
            d = json.loads(body)
            if d.get("status") == 200:
                return True, body, d
            if d.get("status") == 402:
                print("402 額度用完，等 15 分鐘", flush=True); time.sleep(900); continue
        except urllib.error.HTTPError as e:
            d = {"status": e.code, "msg": str(e)[:200]}; body = b""
            if e.code == 402:
                print("HTTP 402，等 15 分鐘", flush=True); time.sleep(900); continue
        except Exception as e:
            d = {"status": None, "msg": str(e)[:200]}; body = b""
        time.sleep(10 * (i + 1))
    return False, body, d


def save(raw, man, name, url, kind, want_date=None, pending_empty=False, extra=None, want_id=None, date_range=None,
         require_date=True, run_log=None):
    """驗證式續跑：已完成就跳過（回傳 None）；否則抓取、驗證、存檔、記 manifest，回傳紀錄。
    pending_empty=True：0 列回應不寫正式檔，記 pending_empty（ok=false），原始回應存 _pending 作證據。"""
    validate = store.finmind_validator(want_date, want_id, date_range, require_date)
    st, why = store.check_existing(raw, name, man, validate)
    if st == "done":
        if run_log is not None:                       # 本次工作「驗證後沿用」的紀錄（Codex 第 3 輪 #9）
            run_log.write(json.dumps({"name": name, "status": "reused_validated", **(extra or {})}, ensure_ascii=False) + "\n")
        return None
    ok, body, d = fetch(url)
    err = validate(body) if ok else str(d.get("msg"))[:200]
    rows = (d.get("data") or []) if ok and err is None else []
    rec = {"name": name, "kind": kind, "url": url, "status": d.get("status"), "source": "FinMind (third-party)",
           "sha256": hashlib.sha256(body).hexdigest() if body else None, "rows": len(rows) if err is None else None,
           "requeued_because": why}
    rec.update(extra or {})
    prev = man.last.get(name) or {}
    if err is not None:
        rec.update(ok=False, state="failed", msg=err)
        if prev.get("first_pending_utc"):                 # 待查期間中途失敗：保留首次待查時間（Codex 第 5 輪 #6）
            rec["first_pending_utc"] = prev["first_pending_utc"]
    elif not rows and pending_empty:
        first = prev.get("first_pending_utc")             # 前一筆是待查或「待查中的失敗」都沿用首次時間
        rec.update(ok=False, state="pending_empty", evidence=store.write_pending(raw, name, body),
                   query_date=want_date, first_pending_utc=first or store.now_utc())   # 期限從第一次待查起算，重查不重置
    else:
        store.write_raw(raw, name, body)
        rec.update(ok=True, state="validated" if rows else "empty_unresolved")
    man.append(rec)
    if run_log is not None:
        run_log.write(json.dumps({"name": name, "status": "fetched_" + rec["state"], **(extra or {})}, ensure_ascii=False) + "\n")
    time.sleep(PACE)
    return rec
