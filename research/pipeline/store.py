"""原始資料存放與「驗證式續跑」共用模組（2026-11-17，Codex 計畫審查第 2 輪 R05／R06）。

一個請求（name）算「已完成」必須同時成立：
  1. 檔案存在（<raw>/<name>.json.gz，或雲端備份還原的未壓縮 <raw>/<name>.json）；
  2. manifest 中該 name 的最後一筆紀錄 ok=true；
  3. 檔案內容（.gz 先解壓）的 SHA-256 ＝ 該紀錄的 sha256；
  4. 內容通過資料集專屬的驗證函式（例如逐日資料每列日期＝查詢日）。
不合格的既有檔案搬到 <raw>/_quarantine/（保留、不刪），再重抓。

紀錄的 state 欄位（ok=true 時）：
  validated        有資料且通過驗證
  empty_unresolved 來源回傳 0 列並已原樣保存；不等於「確認無資料」，QC 一律列為待解缺口，
                   只有人工審查清單 confirmed_no_data.json（含理由與證據）才能把它改判為確認無資料
紀錄的 state 欄位（ok=false 時）：
  pending_empty    近期（觀察窗內）回傳 0 列：原始回應存到 <raw>/_pending/ 作證據，不寫正式檔，下次再查
  failed           連線或驗證失敗（msg 說明原因）
"""
import gzip, hashlib, json, os, datetime


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def raw_path(raw, name):
    """回傳既有檔案路徑（.json.gz 優先，其次還原的 .json）；都沒有回傳 None。"""
    for ext in (".json.gz", ".json"):
        p = os.path.join(raw, name + ext)
        if os.path.exists(p):
            return p
    return None


def read_bytes(p):
    b = open(p, "rb").read()
    return gzip.decompress(b) if p.endswith(".gz") else b


class Manifest:
    """manifest.jsonl 的讀寫；last[name] 為最後一筆紀錄。單一寫入者（由執行器保證同一資料夾不同時跑兩支程式）。"""

    def __init__(self, path):
        self.path = path
        self.last = {}
        if os.path.exists(path):
            for l in open(path, encoding="utf-8-sig"):
                l = l.strip()
                if l:
                    r = json.loads(l)
                    if r.get("name"):
                        self.last[r["name"]] = r

    def append(self, rec):
        rec.setdefault("fetched_utc", now_utc())
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.last[rec["name"]] = rec


def check_existing(raw, name, man, validate):
    """回傳 (狀態, 說明)：done＝已完成；missing＝沒有檔案；invalid＝有檔但不合格（已搬到 _quarantine）。
    同名的 .json.gz 與 .json 兩種格式都檢查（Codex 第 3 輪 #2）：不合格的每一份都隔離；至少一份合格才算 done，
    兩份都合格但內容不同也算不合格（隔離較舊格式 .json）。隔離檔名含時間與隨機碼，不會覆蓋先前證據。
    validate(bytes) -> None 或錯誤字串。"""
    cands = [p for p in (os.path.join(raw, name + ".json.gz"), os.path.join(raw, name + ".json")) if os.path.exists(p)]
    rec = man.last.get(name)
    if not cands:
        return "missing", None
    good, bad = [], []
    for p in cands:
        why = None
        if not rec or not rec.get("ok"):
            why = "manifest 最後一筆不是 ok"
        else:
            try:
                body = read_bytes(p)
                if not rec.get("sha256") or hashlib.sha256(body).hexdigest() != rec["sha256"]:
                    why = "SHA-256 與 manifest 不符"
                else:
                    why = validate(body)
            except Exception as e:
                why = f"讀取失敗：{str(e)[:120]}"
        (bad if why else good).append((p, why))
    for p, why in bad:
        quarantine(raw, p, man, name, why)
    if good:
        if bad:                                      # 隔離事件之後，補一筆有效紀錄，讓請求終態回到 ok（Codex 第 4 輪 #4）
            r2 = {k: v for k, v in rec.items() if k not in ("fetched_utc",)}
            r2.update(state=rec.get("state") or "validated", reinstated_after_quarantine=True, ok=True)
            man.append(r2)
        return "done", None
    return "invalid", "; ".join(w for _, w in bad)


def quarantine(raw, p, man, name, why):
    q = os.path.join(raw, "_quarantine"); os.makedirs(q, exist_ok=True)
    dst = os.path.join(q, os.path.basename(p) + "." + datetime.datetime.now().strftime("%Y%m%d%H%M%S") + "_" + os.urandom(3).hex())
    os.replace(p, dst)
    man.append({"name": name, "ok": False, "state": "quarantined", "msg": why, "moved_to": os.path.relpath(dst, raw)})
    return dst


def write_raw(raw, name, body):
    """原子寫入正式檔（先 .part 再改名）。"""
    p = os.path.join(raw, name + ".json.gz")
    open(p + ".part", "wb").write(gzip.compress(body, 6))
    os.replace(p + ".part", p)
    return p


def write_pending(raw, name, body):
    """回傳相對於 raw 的路徑（可隨資料一起還原到別的資料根目錄；Codex 第 4 輪 #5）。"""
    d = os.path.join(raw, "_pending"); os.makedirs(d, exist_ok=True)
    fn = f"{name}__F{datetime.datetime.now(datetime.timezone.utc):%Y%m%dT%H%M%SZ}_{os.urandom(2).hex()}.json.gz"
    p = os.path.join(d, fn)
    open(p + ".part", "wb").write(gzip.compress(body, 6)); os.replace(p + ".part", p)
    return "_pending/" + fn


def finmind_validator(want_date=None, want_id=None, date_range=None, require_date=True):
    """FinMind 回應的資料契約（Codex 第 3 輪 #7）：status=200、data 為陣列、每列是物件且欄位集合一致、含 date；
    逐日資料每列 date[:10]＝查詢日；逐檔資料每列代號（stock_id／data_id，有此欄時）＝查詢代號、日期在查詢期間內。"""
    def v(body):
        try:
            d = json.loads(body)
        except Exception:
            return "不是合法 JSON"
        if d.get("status") != 200 or not isinstance(d.get("data"), list):
            return f"status {d.get('status')} 或 data 不是陣列"
        rows = d["data"]
        if rows:
            if not all(isinstance(r, dict) for r in rows):
                return "有資料列不是物件"
            keys = set(rows[0])
            if any(set(r) != keys for r in rows):
                return "各列欄位集合不一致"
            if require_date and "date" not in keys:
                return "缺少 date 欄位"
        if want_date is not None:
            bad = [r.get("date") for r in rows if str(r.get("date"))[:10] != want_date]
            if bad:
                return f"{len(bad)} 列日期 ≠ {want_date}（例 {bad[0]}）"
        if want_id is not None and rows:
            idk = "stock_id" if "stock_id" in rows[0] else ("data_id" if "data_id" in rows[0] else None)
            if idk and any(str(r[idk]) != str(want_id) for r in rows):
                return f"有列的 {idk} ≠ {want_id}"
        if date_range is not None and rows:
            a, b = date_range
            out = [r["date"] for r in rows if not (a <= str(r["date"])[:10] <= b)]
            if out:
                return f"{len(out)} 列日期不在 {a}～{b}（例 {out[0]}）"
        return None
    return v
