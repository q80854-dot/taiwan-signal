"""還原演練的逐表核對（2027-01-01）：比較「正式」與「還原出來」兩個資料庫，只讀不寫。

用法（在能連到兩個資料庫的地方執行）：
    LIVE_DATABASE_URL=… RESTORED_DATABASE_URL=… python scripts/restore_check.py [--hash-mb 40] [--json]

- 兩邊的連線都設成唯讀交易，並限制每句時間；只印資料表名稱與數字，不印內容、不印連線字串。
- 比對：資料表、欄位、索引（含失效的）、限制、觸發器、筆數，小於 --hash-mb 的表再比內容指紋（和列的順序無關）。
- 還原點之後正式資料庫還在寫，所以「正式比較多」或內容不同是正常的，列出來給人看；
  「少了資料表／欄位／索引／觸發器」「還原的比正式多」「正式有資料、還原是空的」才算有問題，結束碼 1。
"""
import json
import os
import sys
import time

_COLS = """SELECT c.relname, a.attname || ' ' || format_type(a.atttypid, a.atttypmod) || CASE WHEN a.attnotnull THEN ' not null' ELSE '' END
  FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid WHERE c.relnamespace='public'::regnamespace AND c.relkind='r' AND a.attnum>0 AND NOT a.attisdropped"""
_PARTS = {
    "columns": _COLS,
    "indexes": "SELECT tablename, indexdef FROM pg_indexes WHERE schemaname='public'",
    "constraints": "SELECT conrelid::regclass::text, conname || ' ' || pg_get_constraintdef(oid) FROM pg_constraint WHERE connamespace='public'::regnamespace AND conrelid<>0",
    "triggers": "SELECT tgrelid::regclass::text, pg_get_triggerdef(t.oid) || ' ' || tgenabled::text FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid WHERE NOT tgisinternal AND c.relnamespace='public'::regnamespace",
}
NAMES = {"columns": "欄位", "indexes": "索引", "constraints": "限制", "triggers": "觸發器"}


def snapshot(url: str, hash_mb: float = 40, connect=None) -> dict:
    """讀一個資料庫的結構、筆數與內容指紋。整段在同一個唯讀快照裡，數字彼此一致。"""
    import psycopg2
    from psycopg2 import sql
    con = (connect or psycopg2.connect)(url, connect_timeout=15, options="-c statement_timeout=120000 -c default_transaction_read_only=on")
    try:
        con.set_session(isolation_level="REPEATABLE READ", readonly=True)
        cur = con.cursor()
        cur.execute("SELECT c.relname, pg_total_relation_size(c.oid) FROM pg_class c WHERE c.relnamespace='public'::regnamespace AND c.relkind='r' ORDER BY 1")
        out = {"tables": {n: {"mb": round(b / 1048576, 1)} for n, b in cur.fetchall()}, "parts": {}}
        for k, q in _PARTS.items():
            cur.execute(q)
            out["parts"][k] = sorted(f"{t}: {d}" for t, d in cur.fetchall())
        cur.execute("SELECT count(*) FROM pg_index WHERE NOT indisvalid")
        out["invalid"] = cur.fetchone()[0]
        for n, t in out["tables"].items():
            tb = sql.Identifier(n)
            if t["mb"] <= hash_mb:
                cur.execute(sql.SQL("SELECT count(*), COALESCE(sum(hashtextextended(t::text, 0)::numeric), 0)::text FROM {} t").format(tb))
                t["rows"], t["hash"] = cur.fetchone()
            else:
                cur.execute(sql.SQL("SELECT count(*) FROM {}").format(tb))
                t["rows"], t["hash"] = cur.fetchone()[0], None
        return out
    finally:
        con.close()


def compare(live: dict, back: dict) -> dict:
    """回 {bad: [有問題], look: [要人看一眼], same: 內容也一致的表數, counted: 只比筆數且相同的表, rows}。"""
    bad, look, same, rows, counted = [], [], 0, [], []
    a, b = live["tables"], back["tables"]
    for n in sorted(set(a) | set(b)):
        x, y = a.get(n), b.get(n)
        if not y:
            bad.append(f"還原的沒有資料表 {n}（正式 {x['rows']:,} 筆）")
            continue
        if not x:
            look.append(f"正式沒有資料表 {n}（還原 {y['rows']:,} 筆），可能是還原點之後刪掉的")
            continue
        eq = x["rows"] == y["rows"] and (x["hash"] is None or y["hash"] is None or x["hash"] == y["hash"])
        rows.append({"table": n, "live": x["rows"], "restored": y["rows"], "hashed": x["hash"] is not None and y["hash"] is not None, "same": eq})
        if eq and not rows[-1]["hashed"]:
            counted.append(n)                       # 1/2：表太大只比筆數，不能說內容相同
        elif eq:
            same += 1
        elif x["rows"] and not y["rows"]:
            bad.append(f"{n}：正式 {x['rows']:,} 筆，還原是空的")
        elif y["rows"] > x["rows"]:
            look.append(f"{n}：還原 {y['rows']:,} 筆比正式 {x['rows']:,} 筆多，確認是不是排程清掉的舊資料")
        else:
            look.append(f"{n}：正式 {x['rows']:,} 筆、還原 {y['rows']:,} 筆" + ("，筆數相同但內容有更新" if x["rows"] == y["rows"] else ""))
    for k, zh in NAMES.items():
        for d in sorted(set(live["parts"][k]) - set(back["parts"][k])):
            bad.append(f"還原的少了{zh}：{d}")
        for d in sorted(set(back["parts"][k]) - set(live["parts"][k])):
            look.append(f"正式沒有這個{zh}：{d}")
    if back["invalid"]:
        bad.append(f"還原的有 {back['invalid']} 個失效的索引")
    return {"bad": bad, "look": look, "same": same, "counted": counted, "tables": len(rows), "rows": rows}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    urls = [os.environ.get(k, "").strip() for k in ("LIVE_DATABASE_URL", "RESTORED_DATABASE_URL")]
    if not all(urls):
        print("要先設定 LIVE_DATABASE_URL 與 RESTORED_DATABASE_URL")
        return 2
    if urls[0] == urls[1]:
        print("兩個連線是同一個資料庫，比了也沒有意義")
        return 2
    mb, out, t0 = float(argv[argv.index("--hash-mb") + 1]) if "--hash-mb" in argv else 40, [], time.monotonic()
    for name, u in zip(("正式", "還原"), urls):
        try:
            out.append(snapshot(u, mb))
        except Exception as e:                       # 錯誤原文可能帶主機名稱，只印種類
            print(f"{name}資料庫讀取失敗：{type(e).__name__}")
            return 2
    r = compare(*out)
    if "--json" in argv:
        print(json.dumps(r, ensure_ascii=False))
        return 1 if r["bad"] else 0
    print(f"比了 {r['tables']} 張表，{r['same']} 張筆數與內容都相同，{time.monotonic() - t0:.0f} 秒")
    if r["counted"]:
        print(f"另有 {len(r['counted'])} 張只確認筆數相同、沒有核對內容：{'、'.join(r['counted'])}（要核對內容就把 --hash-mb 調大再跑一次）")
    for h, xs in (("有問題", r["bad"]), ("要看一眼（還原點之後的寫入通常是這種）", r["look"])):
        print(f"\n{h}：{len(xs)} 項")
        for x in xs:
            print("  " + x)
    return 1 if r["bad"] else 0


if __name__ == "__main__":
    sys.exit(main())
