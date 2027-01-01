"""
state_store.py — 資料庫管理 v2.0（SQLite / Postgres 雙後端）
儲存：訊號記錄、績效統計、掃描歷史、meta 資料

★ 修正：2026-09-16——使用者要求核對歷年訊號時發現：Render 上這個 Web Service
沒有掛 Persistent Disk，SQLite 檔案路徑（instance/twstock.db）是容器本機的
暫存空間，每次重新部署（本專案至今已部署15次以上）容器都會重建、SQLite檔案
就會被清空歸零。這代表 get_performance_summary() 的勝率/已平倉筆數統計，
事實上從系統上線以來從未真正累積過——不是策略打不贏，是這個統計數字實際上
幾乎沒被量測過。使用者選擇方案B：改用 Render Postgres（真正的持久化資料庫，
不隨部署清空、不受容器重建影響）。

做法：有設定 DATABASE_URL 環境變數（Render Postgres 會自動提供）就走 Postgres，
沒有設定（例如本機開發、或環境變數還沒接上）則自動退回原本的 SQLite 行為，
兩種模式下對外的方法簽章、回傳格式完全一致，app.py/scanner.py 等呼叫端
不需要跟著修改。
"""
import sqlite3, json, logging, os, re, threading, time
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional, Any

import inst_dealer
from config import SYSTEM
import db_guard
import source_watch

logger = logging.getLogger(__name__)

# ── Champion provenance（治理 TS-GOV-001，2026-11-08）──
# 每筆訊號在落盤時，把「產生它的 Champion 策略版本」寫進 raw_json，讓任何一筆
# 歷史訊號都能回溯到當時生效的策略/風控常數雜湊（config_hash）。純 metadata，
# 不參與任何決策、不改任何策略值；config_hash 在同一進程內穩定，故快取一次即可。
_PROVENANCE_CACHE: Optional[Dict[str, str]] = None
# ★ 12/05 稽核 F-01：會改變訊號、但不在 config_hash（strategy_version._TRACKED）裡的行為旗標，另外記到每筆訊號。
#   新增這類旗標時要一併加到這裡（tests/test_audit_ops0_1205.py 會比對 config 實際值）。
_BEHAVIOR_FLAGS = ("LONG_BLOCK_WHEN_REGIME_MISSING", "OTC_FUNDAMENTALS_IN_SCAN", "LEGACY_SIGNAL_EXPIRE_DAYS")



def _valid_session(v) -> Optional[str]:
    """target_session 只收 YYYY-MM-DD；其他值（含缺值）存 NULL，不進業務唯一鍵（F-05）。"""
    s = str(v or "")
    return s if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else None


def tpe_date_of(iso) -> str:
    """ISO 時間字串（資料庫存 UTC）→ 臺北日期 YYYY-MM-DD。日期一律以臺北時間計算；
    沒有時區的字串視為 UTC；只有日期或無法解析時原樣取前 10 碼。"""
    s = str(iso or "")
    if len(s) <= 10:
        return s[:10]
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    except Exception:
        return s[:10]

def _champion_provenance() -> Dict[str, str]:
    """回傳 {'strategy_version':..., 'config_hash':...}；取不到時回空字典（絕不讓落盤失敗）。"""
    global _PROVENANCE_CACHE
    if _PROVENANCE_CACHE is None:
        try:
            import strategy_version as _sv
            prov = {
                "strategy_version": _sv.strategy_version(),
                "config_hash": _sv.config_hash(),
            }
            # ★ 12/05 稽核 F-01：同一個 config_hash 下，未納入雜湊的行為旗標改值、或部署不同程式版本時，
            #   原本查不出訊號是哪一版產生的。只「另外記錄」部署 commit 與行為旗標；不動 _TRACKED、雜湊不變。
            #   只記不含個人資料的旗標（不記本金等私人設定）。
            import config as _cfg
            commit = (os.environ.get("RENDER_GIT_COMMIT") or "")[:12]
            if commit:
                prov["code_commit"] = commit
            prov["behavior_flags"] = {
                n: getattr(_cfg, n) for n in _BEHAVIOR_FLAGS if hasattr(_cfg, n)}
            _PROVENANCE_CACHE = prov
        except Exception as e:
            # ★ 12/05 拆分後審查：失敗時不再把空字典快取到程序結束（否則之後每筆訊號都缺血緣欄位）；下次落盤再試。
            logger.warning(f"_champion_provenance 取得失敗（略過，不影響落盤；下次再試）：{e}")
            return {}
    return _PROVENANCE_CACHE

# ★ 修正：2026-10-18——交易紀錄顯示「外資買超 +52,829,071張」：數字是「股」卻標成「張」。
# 根因：T86 的單位換算（股→張，÷1000）是 2026-10-10 才合併上線（見 data_fetcher._inst_try
# 的 2026-10-06 單位修正說明），在那之前產生、存進資料庫的訊號 inst_signal 字串就把「股」
# 直接標成「張」，這些歷史字串無法重新推導，只能在「顯示當下」校正。
# 這裡只做『顯示時』的非破壞性校正（不改寫資料庫），且用兩道彼此獨立、都不會誤傷正確資料
# 的判準，才改（÷1000 剛好反轉當初缺少的換算，數值精準還原）：
#   (1) 產生時間早於 2026-10-10（修正合併日）＝一定是舊格式 → 一律校正，大小不限；
#   (2) 單一個股單日外資買賣超在「張」的量級，實務上不可能達到 30 萬張（＝3 億股），
#       凡 |數字| ≥ 300,000 必為「股」被標成「張」→ 校正（涵蓋合併當天邊界的漏網者）。
# 兩道都不會把正確的「張」數字誤判（正確值永遠 < 30 萬張，且 2026-10-10 以後已正確換算）。
_INST_UNIT_FIX_DATE = "2026-10-10"       # T86 股→張換算合併上線日（之前的訊號字串為舊格式）
_INST_LOTS_IMPOSSIBLE = 300_000          # 單一個股單日外資買賣超「張」的物理上限（保守值）
_INST_NUM_RE = re.compile(r"([+-]?)(\d[\d,]*)\s*張")


def _lots_round(shares: int) -> int:
    """股數換算成張（四捨五入、正負對稱），與 data_fetcher._lots 一致。"""
    return int((abs(shares) + 500) // 1000) * (1 if shares >= 0 else -1)


def normalize_legacy_inst_signal(sig: Dict) -> Dict:
    """把舊格式（股被標成張）的 inst_signal 字串在顯示時校正為正確的「張」。
    就地修改並回傳同一個 dict；非 dict 或無需校正時原樣回傳。"""
    try:
        txt = sig.get("inst_signal") or ""
        if "張" not in txt:
            return sig
        gen = sig.get("generated_at") or ""
        legacy_by_date = bool(gen) and gen < _INST_UNIT_FIX_DATE

        def _repl(m):
            sign, digits = m.group(1), m.group(2)
            val = int(digits.replace(",", ""))
            if sign == "-":
                val = -val
            if not (legacy_by_date or abs(val) >= _INST_LOTS_IMPOSSIBLE):
                return m.group(0)                      # 正確資料：不動
            fixed = _lots_round(val)
            return f"{fixed:+,}張"                      # 還原成張（保留正負號與千分位）

        new_txt = _INST_NUM_RE.sub(_repl, txt)
        if new_txt != txt:
            sig["inst_signal"] = new_txt
    except Exception as e:
        logger.warning(f"normalize_legacy_inst_signal 失敗（原樣顯示）：{e}")
    return sig


# ── 單位治本（治理 TS-DATA-001，2026-11-08）──
# 根因：DB `signals` 表的欄位名叫 `suggested_lots`，但歷史遺留實際存的是「股數」。
# 於是同一個名字依來源有兩種語意（記憶體訊號 dict＝張；DB 列＝股），讀取端必須「知道自己
# 的來源」才不會 1000× 誤讀（見 docs/UNIT_AUDIT_2026-11-06.md）。治本做法不是去翻動
# 既有 `suggested_lots` 的值（那會逼所有讀取端同時改、且會打到風控路徑），而是在『資料存取
# 邊界』一律補上一個語意明確、不可混淆的 `suggested_shares`（股）欄位——任何下游都改讀它，
# 就不必再去猜那個歷史欄位名的意思。純附加、不改既有欄位值，故今日數值完全不變、零回歸。
def with_share_units(row: Dict) -> Dict:
    """就地為一筆 DB 訊號列補上明確的 `suggested_shares`（股）。
    DB 的 `suggested_lots` 歷史遺留實際存股數，故 shares 直接取該值；`suggested_lots` 本身
    不更動（維持與既有讀取端/風控路徑的相容）。已帶 suggested_shares 者不覆蓋。"""
    # ★ 2026-11-27（週報 P1-1）：標記 schema，讓 quantity.resolve_shares() 依 schema（而非數值大小）
    # 判斷 suggested_lots 的單位；非整數／負值／非有限值不再被 int() 靜默截斷，留給解析端判為 invalid。
    try:
        import quantity as _q
        row.setdefault("qty_unit_schema", _q.SCHEMA_DB_ROW)
        if row.get("suggested_shares") is None and row.get("suggested_lots") is not None:
            _r = _q.resolve_shares(row)
            if _r.trusted:
                row["suggested_shares"] = _r.shares
            else:
                logger.error(f"with_share_units：訊號 {row.get('id')} 數量無法解析（{_r.status}：{_r.reason}），不補 suggested_shares")
    except Exception as e:
        logger.warning(f"with_share_units 失敗（原樣回傳）：{e}")
    return row


def _save_shares(sig: Dict):
    """★ 2026-11-27（週報 P1-1）：寫入 DB suggested_lots 欄（實存股數）。舊寫法缺 suggested_shares 時會把
    記憶體訊號的『張數』當股數寫入、全缺時捏造 1 股。改由 quantity 依 schema 解析；無法可信解析者寫 NULL
    （下游風控讀到即 fail closed），並記錄原因。"""
    import quantity as _q
    r = _q.resolve_shares(sig, sig.get("qty_unit_schema") or _q.SCHEMA_ENGINE)
    if not r.trusted:
        logger.error(f"save_signal：訊號 {sig.get('id')} 數量無法解析（{r.status}：{r.reason}），suggested_lots 寫入 NULL")
        return None
    return r.shares


DB_PATH = SYSTEM["db_path"]

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
USE_PG = bool(DATABASE_URL)


def prod_db_misconfigured() -> bool:
    """★ 2026-12-02 Codex 審查 [04]：正式環境（Render）卻沒有 DATABASE_URL＝退回本機 SQLite。重啟即遺失、
    與另一個實例資料分岔（假空、重複推播）。此時健檢判 fail，掃描不寫入、不推播正式訊號。"""
    return bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID")) and not USE_PG

if USE_PG:
    import psycopg2
    import psycopg2.extras
    import psycopg2.extensions
    # Render/一般雲端供應商常給 "postgres://" 開頭的連線字串，
    # psycopg2 本身可以接受，但保留正規化以避免未來換成需要 "postgresql://" 的工具時出錯。
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)


# 1/1 審查：這些紀錄都是「先讀舊的、加上新的、再整份寫回」。get_meta 讀取失敗會回預設值，接著寫回就把歷史洗掉，
# 所以讀失敗後拒絕寫入，直到下一次讀成功。只列歷史與已通知清單；掃描、風控、訊號的鍵不在內，行為不變。
ACCUM_META = frozenset(("crawler_speed", "crawler_diag", "bfi82u_hist", "inst_partial", "margin_balance_history", "short_hist",
                        "index_last", "econ_last_good", "feed_seen_state", "sec_learn", "security_actions", "login_watch:owner_events",
                        "login_watch:stats", "watch_flags_seen", "rev_seen", "cross_check", "content_audit_daily"))
ACCUM_PREFIX = ("login_watch:p:",)
_unread_meta: set = set()
_unread_here = threading.local()          # 這條執行緒上次讀失敗的鍵：別人讀成功不算數，自己手上那份仍是空的（1/1 審查）


def _mark_unread(key: str, bad: bool) -> None:
    mine = getattr(_unread_here, "keys", None)
    if mine is None:
        mine = _unread_here.keys = set()
    for s in (_unread_meta, mine):
        (s.add if bad else s.discard)(key)


def _is_unread(key: str) -> bool:
    return key in _unread_meta or key in getattr(_unread_here, "keys", ())


class _CursorShim:
    """讓呼叫端可以繼續用 conn.execute(...)（沿用 SQLite 的寫法），
    內部依後端轉成 psycopg2 的 cursor.execute(...)，並把 '?' 佔位符轉成 '%s'。"""
    def __init__(self, raw, is_pg: bool, tx: "Optional[_PgTx]" = None):
        self._raw = raw          # sqlite3.Connection 或 psycopg2 cursor
        self._pg = is_pg
        self._pid = os.getpid()
        self._tx = tx            # 12/27：網頁查詢上限與「連線剛斷」的處理（只有 Postgres）

    def _same_process(self):
        # 12/06 F-02（Codex）：fork 前借出的連線不在子程序送 SQL（會和父程序搶同一條連線）
        if self._pid != os.getpid():
            raise psycopg2.InterfaceError("連線屬於父程序（fork 前借出），子程序不可使用")

    def _is_ddl(self, sql: str, force: bool = False) -> bool:
        """12/06 P2 審查 L1：各模組第一次使用時才建表／加欄位／建索引（CREATE、ALTER、DROP），
        維持改版前「等到拿到鎖為止」，不受 5 秒 lock_timeout 限制（逾時會讓建表失敗、該功能整段報錯）。"""
        return bool(PG_LOCK_TIMEOUT_MS) and (force or sql.lstrip().upper().startswith(("CREATE", "ALTER", "DROP")))

    def _run_ddl(self, sql: str, params=None):
        """只有這一句 DDL 不設等鎖上限；執行完立刻恢復（同一筆交易之後的一般讀寫仍受 lock_timeout，Codex 12/06）。
        租約、推播去重、啟動建表（_critical／_no_lock_timeout）本來就整筆不設上限，不恢復。"""
        self._raw.execute("SET LOCAL lock_timeout = 0")
        try:
            if params is None:
                self._raw.execute(sql)
            else:
                self._raw.execute(sql, params)
        finally:
            if not (getattr(_STMT_TLS, "no_lock_timeout", False) or getattr(_STMT_TLS, "critical", False)):
                try:
                    self._raw.execute(f"SET LOCAL lock_timeout = {int(PG_LOCK_TIMEOUT_MS)}")
                except Exception:
                    pass        # DDL 失敗後交易已中止，這句也會失敗；交易會整筆 rollback，不影響下一筆

    def _guard(self, send, sql: str, ddl: bool = False):
        """送出一句 SQL（12/27）。
        ① 這條連線剛用過、取出時沒有問資料庫還在不在（見 _checkout），而這是交易的第一句：
           - 讀取（SELECT）：直接送；若連線其實已斷，換一條新的重送一次（前面什麼都沒做過，重讀不會改變任何資料）。
           - 其他（寫入、建表）：先確認連線還活著才送，斷了就先換連線。寫入一旦送出就不會再送第二次。
        ② 網頁請求另有時間上限（db_guard）：資料庫端取消；完全沒有回應時由看門狗切斷。"""
        tx = self._tx
        if tx is None:
            return send("")
        first, tx.started = not tx.started, True
        read = sql.lstrip()[:7].upper().startswith("SELECT")
        if first and tx.unchecked and not read:
            tx.unchecked = False
            if not _conn_alive_in(tx.conn, tx.web):
                self._raw = tx.renew()
        try:
            tx.send(send, ddl)
        except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
            if isinstance(e, psycopg2.extensions.QueryCanceledError) or tx.fired or not (first and read and tx.unchecked) \
                    or self._pid != os.getpid():
                raise
            self._raw = tx.renew()
            tx.send(send, ddl)

    def execute(self, sql: str, params: tuple = ()):
        if self._pg:
            self._same_process()
            if self._is_ddl(sql):
                self._guard(lambda pre: self._run_ddl(sql.replace("?", "%s"), params), sql, ddl=True)
            else:
                self._guard(lambda pre: self._raw.execute(pre + sql.replace("?", "%s"), params), sql)
            return self._raw
        return self._raw.execute(sql, params)

    def executemany(self, sql: str, rows):
        """同一句寫入很多列：Postgres 把多句併成一次來回（逐句執行、順序與結果和一句一句送相同），SQLite 用內建的。"""
        rows = list(rows)
        if not rows:
            return
        if self._pg:
            self._same_process()
            q = sql.replace("?", "%s")
            for i in range(0, len(rows), 200):             # 每 200 列一句，各自有查詢上限與看門狗（1/1：原本整批繞過）
                def send(pre, part=rows[i:i + 200]):
                    if pre:
                        self._raw.execute(pre)
                    psycopg2.extras.execute_batch(self._raw, q, part, page_size=200)
                self._guard(send, sql)
        else:
            self._raw.executemany(sql, rows)

    def executescript(self, sql: str):
        # psycopg2 cursor.execute 可以一次送出多個以 ; 分隔的 DDL 陳述句，不需要 executescript
        if self._pg:
            self._same_process()
            if self._is_ddl(sql, force=True):              # executescript 只用於建表／建索引
                self._guard(lambda pre: self._run_ddl(sql), sql, ddl=True)
            else:
                self._guard(lambda pre: self._raw.execute(pre + sql), sql)
        else:
            self._raw.executescript(sql)


# ★ 2026-12-03 速度稽核：資料庫連線池。原本每次讀寫都新開一條 Postgres 連線（TLS 握手＋驗證），
# 一頁 /api/state 就要開關十幾次。改成用完放回閒置池、下一次直接拿來用。
# 不改任何查詢與資料。池裡沒有閒置連線就新開一條（與以前相同）；放回時閒置池已滿就直接關掉，
# 所以尖峰時的行為和以前一樣，只是平常少了大量重複連線。
# 只放回「交易已結束、沒出錯」的連線；每次取出都先 SELECT 1 確認還活著（資料庫重啟或維護時，
# 閒置連線會被切斷但程式要到下次使用才知道），死的丟掉換新的，不讓真正的讀寫撞上壞連線。
# 池子依程序（PID）分開：gunicorn fork 之後子程序不會拿到父程序的連線。
# （不用 psycopg2.pool：它只保留 minconn 條閒置連線，其餘用完就關，minconn 又會在啟動時一次全部連上。）
# tcp_user_timeout：網路無聲斷線（沒有回 reset）時，送出的資料 30 秒沒被確認就判定斷線，
# 不會等作業系統預設的十幾分鐘重傳逾時（連線重用後這種情況才會出現在查詢途中）。
_PG_CONNECT_KW = dict(connect_timeout=10, keepalives=1, keepalives_idle=30,
                      keepalives_interval=10, keepalives_count=3, tcp_user_timeout=30000)


def _env_int(name, default, lo, hi):
    try:
        return max(lo, min(hi, int(os.environ.get(name, default))))
    except Exception:
        return default


PG_POOL_MAX = _env_int("PG_POOL_MAX", 5, 0, 40)    # 最多保留幾條閒置連線；0＝關閉連線池（回到每次新開）
# 預設 5：正式資料庫方案 1GB，12/02～12/03 記憶體已用 60～92%，先保守，觀察後再調整。
# ★ 12/05 稽核 F-02：PG_POOL_MAX 只限「閒置」連線，同時開啟的連線數原本沒有上限（尖峰時每個執行緒各開一條）。
#   PG_MAX_OPEN＝本程序同時開啟（使用中＋閒置）的連線總數上限；滿了就等別的請求還回來，最多等 PG_OPEN_WAIT_S 秒，
#   等不到就拋 OperationalError（與資料庫連不上相同，呼叫端既有的「讀不到」處理照常運作），不會無限排隊。
#   預設 30：gunicorn 12 執行緒＋排程與掃描的工作執行緒；部署重疊時兩個實例共 60 條，低於 Render 1GB 方案的 100 條上限。0＝不設上限。
PG_MAX_OPEN = _env_int("PG_MAX_OPEN", 30, 0, 200)
PG_OPEN_WAIT_S = _env_int("PG_OPEN_WAIT_S", 15, 1, 120)
# ★ 12/05 稽核 F-02：只對「本服務開的連線」設定（連線參數 options，不改資料庫全域設定、不設全域 statement_timeout）。
#   lock_timeout：等鎖超過 5 秒就放棄（拋錯＝與讀寫失敗相同處理），避免一筆卡住的交易拖住後面所有請求；
#   idle_in_transaction_session_timeout：交易開著卻 60 秒沒有動作（程式卡住或忘了結束）就由資料庫切斷，放掉它持有的鎖。
#   0＝不設。啟動時的建表／加欄位（_init_db）維持原本「等到拿到鎖為止」的行為（見 _no_lock_timeout）。
PG_LOCK_TIMEOUT_MS = _env_int("PG_LOCK_TIMEOUT_MS", 5000, 0, 600000)
PG_IDLE_TX_TIMEOUT_MS = _env_int("PG_IDLE_TX_TIMEOUT_MS", 60000, 0, 3600000)
_pool_lock = __import__("threading").Lock()
_pool_cv = __import__("threading").Condition(_pool_lock)
_idle = []                                          # [(連線, 放回時間)]，後進先出
_open_n = 0                                         # 本程序目前開著的連線數（使用中＋閒置；F-02 上限用）
_pool_pid = os.getpid()
_inherited = []                                     # fork 後從父程序繼承的連線：留著不用也不關
_conn_pid = {}                                      # id(連線) → 開這條連線的程序 PID（psycopg2 連線物件不能加屬性）


def _after_fork_in_child():
    # 子程序：換一把新鎖（父程序 fork 當下若有執行緒拿著鎖，子程序會永遠等不到），
    # 繼承來的連線移到 _inherited 保留參照——若被回收，psycopg2 會送出結束訊息，切斷父程序那一條。
    global _pool_lock, _pool_cv, _pool_pid, _open_n
    _pool_lock = __import__("threading").Lock()
    _pool_cv = __import__("threading").Condition(_pool_lock)
    _inherited.extend(c for c, _ in _idle)
    _idle.clear()
    _open_n = 0                                     # 繼承來的連線不算子程序的額度
    _pool_pid = os.getpid()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork_in_child)


# 開機時資料庫連不上，最多重試多久（秒）。gunicorn 啟動逾時是 120 秒，要留時間給後面的匯入。
DB_BOOT_RETRY_S = _env_int("DB_BOOT_RETRY_S", 70, 0, 90)


def _db_not_ready(e) -> bool:
    """開機時值得再試的錯誤：連不上、連線中斷、正在啟動或切換（唯讀）。"""
    return (isinstance(e, (psycopg2.OperationalError, psycopg2.InterfaceError))
            or str(getattr(e, "pgcode", "") or "") in ("25006", "57P01", "57P02", "57P03"))


def _session_options(base: str = "") -> str:
    """F-02：本服務連線的 Postgres 參數（libpq options）。保留連線字串裡原有的 options。"""
    opts = [base.strip()] if (base or "").strip() else []
    if PG_LOCK_TIMEOUT_MS:
        opts.append(f"-c lock_timeout={int(PG_LOCK_TIMEOUT_MS)}")
    if PG_IDLE_TX_TIMEOUT_MS:
        opts.append(f"-c idle_in_transaction_session_timeout={int(PG_IDLE_TX_TIMEOUT_MS)}")
    return " ".join(opts)


def _new_pg_conn():
    kw = dict(_PG_CONNECT_KW)
    try:
        base = psycopg2.extensions.parse_dsn(DATABASE_URL).get("options", "")
    except Exception:
        base = ""
    opts = _session_options(base)
    if opts:
        kw["options"] = opts
    if getattr(_STMT_TLS, "connect_s", None):       # 12/27：網頁請求與開機重試用較短的連線逾時（見 _checkout、_init_db）
        kw["connect_timeout"] = int(_STMT_TLS.connect_s)
    return psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor, **kw)


def _open_new(deadline: float):
    """在總數上限內新開一條連線；上限已滿就等別人還回或關掉，到 deadline（單調時鐘）仍沒有空位就拋 OperationalError。
    跨實例租約與推播去重（_critical）不受上限限制：等不到連線時它們會「放行」，上限反而可能造成重複執行（Codex 12/06）。"""
    global _open_n
    import time as _t
    with _pool_cv:
        if PG_MAX_OPEN and not getattr(_STMT_TLS, "critical", False):
            while _open_n >= PG_MAX_OPEN and not _idle:
                left = deadline - _t.monotonic()
                if left <= 0:
                    raise psycopg2.OperationalError(
                        f"資料庫連線數已達上限 {PG_MAX_OPEN}，等候期限內仍無空位")
                _pool_cv.wait(left)
            if _idle:
                return None                         # 等待期間有人放回閒置連線：回頭去拿那一條
        _open_n += 1
    try:
        c = _new_pg_conn()
        with _pool_cv:
            _conn_pid[id(c)] = os.getpid()          # 記住是哪個程序開的（fork 後在子程序歸還時辨識）
        return c
    except BaseException:
        with _pool_cv:
            _open_n = max(0, _open_n - 1)
            _pool_cv.notify()
        raise


def _discard(c):
    """關掉一條本程序開的連線並釋出額度（每條連線只能經過這裡一次）。"""
    global _open_n
    _close_quiet(c)
    with _pool_cv:
        _conn_pid.pop(id(c), None)
        _open_n = max(0, _open_n - 1)
        _pool_cv.notify()


@contextmanager
def _critical():
    """跨實例租約、推播去重：維持改版前的行為（不受連線總數上限、不受 lock_timeout），
    避免新的逾時讓這些「出錯就放行」的路徑更常放行。"""
    prev = getattr(_STMT_TLS, "critical", False)
    _STMT_TLS.critical = True
    try:
        yield
    finally:
        _STMT_TLS.critical = prev


@contextmanager
def _no_lock_timeout():
    """啟動時的建表與加欄位：維持原本「等到拿到鎖為止」（部署重疊時舊實例可能正在寫入；逾時會讓新實例啟動失敗）。"""
    prev = getattr(_STMT_TLS, "no_lock_timeout", False)
    _STMT_TLS.no_lock_timeout = True
    try:
        yield
    finally:
        _STMT_TLS.no_lock_timeout = prev


def _conn_alive(c) -> bool:
    try:
        with c.cursor() as k:
            k.execute("SELECT 1")
        c.rollback()
        return True
    except Exception:
        return False


def _conn_alive_in(c, web) -> bool:
    """網頁請求（web 有值）的存活檢查另有短上限：對方完全不回應時不陪等，並讓接下來幾秒的網頁請求直接失敗。"""
    if web is None:
        return _conn_alive(c)
    with db_guard.watch(c, db_guard.WEB_PING_S) as w:
        alive = _conn_alive(c)
    if w.fired:
        db_guard.failed("存活檢查逾時")
        raise psycopg2.OperationalError("資料庫沒有回應")
    return alive


def _close_quiet(c):
    try:
        c.close()
    except Exception:
        pass


_STMT_TLS = __import__("threading").local()


@contextmanager
def statement_timeout(ms: int):
    """2026-12-04：在這個執行緒內，每次交易的 SQL 最多跑 ms 毫秒（Postgres 的 SET LOCAL，交易結束自動還原）。
    只給維運中心這類「讀不到就顯示讀不到」的唯讀查詢用；一般寫入與批次不受影響。SQLite 不支援，無作用。"""
    prev = getattr(_STMT_TLS, "ms", None)
    _STMT_TLS.ms = int(ms)
    try:
        yield
    finally:
        _STMT_TLS.ms = prev


@contextmanager
def must_try():
    """安全寫入（登入、登出、同意、停權、凍結、稽核、本人確認…）：一定真的試一次資料庫，不因為「這個請求前面已經慢過」
    或網頁斷路就直接拒絕。單次上限照舊（開連線、等空位、單一查詢）。可以當裝飾器，函式裡呼叫到的寫入都算。"""
    prev = getattr(_STMT_TLS, "must", False)
    _STMT_TLS.must = True
    try:
        yield
    finally:
        _STMT_TLS.must = prev


class SecureStore:
    """安全相關模組用的資料庫入口：直接連線與 meta 寫入都套 must_try；其餘（讀取 meta 等）原樣轉給 store。
    這些模組的 _store() 都回傳它，之後在裡面新增寫入會自動套用。"""
    _WRITES = ("set_meta", "set_meta_many", "set_meta_if_absent", "delete_meta")

    def __init__(self, st):
        self._st = st

    @contextmanager
    def _conn(self):
        with must_try(), self._st._conn() as c:
            yield c

    def __getattr__(self, k):
        v = getattr(self._st, k)
        return must_try()(v) if k in self._WRITES else v


# 12/27 穩定度：放回不到這麼久的連線，取出時不再問一次資料庫還在不在（每次讀寫因此少一次往返；資料庫離得遠或變慢時差很多）。
# 改看本機網路端：對方已關閉就看得出來；看不出來的（剛好在這一刻斷）由 _CursorShim._guard 處理。
PG_SKIP_CHECK_S = 5.0


def _checkout(web=None):
    """從閒置池拿一條可用連線；沒有就新開（受 PG_MAX_OPEN 總數上限）。連不上資料庫時照舊拋出 OperationalError。
    回傳 (連線, 是否略過了存活檢查)。web：網頁請求的查詢上限秒數（None＝排程、掃描，照原本的等待時間）。"""
    global _pool_pid, _open_n
    import time as _t
    deadline = _t.monotonic() + (PG_OPEN_WAIT_S if web is None else min(PG_OPEN_WAIT_S, db_guard.WEB_OPEN_WAIT_S))
    # 整次取用共用一個截止時間（被喚醒後沒搶到也不重算）
    while True:
        with _pool_lock:
            if _pool_pid != os.getpid():            # 保險：沒經過 register_at_fork 的 fork
                _inherited.extend(x for x, _ in _idle)
                _idle.clear()
                _open_n = 0
                _pool_pid = os.getpid()
            c, put_at = _idle.pop() if _idle else (None, 0.0)
        if c is None:
            c = _open_web(deadline) if web is not None else _open_new(deadline)
            if c is None:
                continue                            # 等待期間有閒置連線被放回，回頭取用
            return c, False
        if c.closed:
            _discard(c)
            continue
        if 0 <= _t.time() - put_at < PG_SKIP_CHECK_S and db_guard.quiet(c):
            return c, True
        try:
            alive = _conn_alive_in(c, web)
        except psycopg2.OperationalError:
            _discard(c)
            raise
        if not alive:
            _discard(c)
            continue
        return c, False


def _open_web(deadline: float):
    """網頁請求開新連線：逾時較短；連不上就讓接下來幾秒的網頁請求直接失敗（見 db_guard）。"""
    _STMT_TLS.connect_s = db_guard.WEB_CONNECT_S
    try:
        return _open_new(deadline)
    except psycopg2.OperationalError as e:
        if "已達上限" not in str(e):                       # 連線數滿了不算資料庫故障
            db_guard.failed("開不了連線")
        raise
    finally:
        _STMT_TLS.connect_s = None


class _PgTx:
    """一次 _conn() 區塊用到的連線與狀態（12/27）。"""

    def __init__(self, web):
        self.web = web                  # 網頁請求的單一查詢上限（秒）；None＝不設限
        self.started = False            # 這筆交易送過 SQL 沒有
        self.limited = False            # 資料庫端的查詢上限設了沒有
        self.prepared = False           # 這筆交易的 SET LOCAL 送過沒有（和第一句一起送，見 send）
        self.fired = False              # 看門狗切斷過
        self.conn, self.unchecked = _checkout(web)
        self.cur = None

    def open_cursor(self):
        self.cur = self.conn.cursor()
        return self.cur

    def _prepare(self):
        """這筆交易的 SET LOCAL。一定在存活檢查之後（檢查完會 rollback，先設的會被撤銷）、而且在看門狗之內送。"""
        if getattr(_STMT_TLS, "ms", None):
            self.cur.execute(f"SET LOCAL statement_timeout = {int(_STMT_TLS.ms)}")
        if PG_LOCK_TIMEOUT_MS and (getattr(_STMT_TLS, "no_lock_timeout", False)
                                   or getattr(_STMT_TLS, "critical", False)):
            self.cur.execute("SET LOCAL lock_timeout = 0")       # F-02：啟動建表、租約與推播去重維持原本的等鎖行為
        self.prepared = True

    def renew(self):
        """這條連線其實已經斷了、而交易還沒做過任何事：丟掉，換一條確認過的。"""
        old, self.conn = self.conn, None
        _close_cursor(self.cur)
        self.cur = None
        _discard(old)
        while True:
            c, unchecked = _checkout(self.web)
            if unchecked:                           # 同一批剛放回的連線多半一起斷了：這次一定要確認
                try:
                    alive = _conn_alive_in(c, self.web)
                except psycopg2.OperationalError:
                    _discard(c)
                    raise
                if not alive:
                    _discard(c)
                    continue
            break
        self.conn, self.unchecked, self.limited, self.prepared = c, False, False, False
        return self.open_cursor()

    def send(self, fn, ddl: bool):
        """fn(前綴)：送出一句 SQL。上限和這筆交易的第一句一起送（同一次往返），建表不設（可能要等別的實例的鎖）。"""
        ms = getattr(_STMT_TLS, "ms", None)
        if self.web is None and not ms:
            if not self.prepared:
                self._prepare()
            return fn("")
        secs = min(x for x in (self.web, ms and ms / 1000) if x)      # 維運中心在背景計算時也有自己的查詢上限
        pre = "" if (ddl or self.limited or ms) else \
            f"SET LOCAL statement_timeout = {int(self.web * 1000)}; "
        with db_guard.watch(self.conn, (max(secs, 20.0) if ddl else secs) + db_guard.WEB_GRACE_S) as w:
            try:
                if not self.prepared:
                    self._prepare()
                fn(pre)
                self.limited = self.limited or bool(pre)
            except psycopg2.extensions.QueryCanceledError:
                if not ms:
                    db_guard.mark_slow()
                raise
            except psycopg2.Error:
                if w.fired:
                    self.fired = True
                    if self.web is not None:
                        db_guard.failed("查詢沒有回應")
                raise
        if self.web is not None:
            db_guard.ok()

    def commit(self):
        if self.web is None or not self.started:
            return self.conn.commit()
        with db_guard.watch(self.conn, self.web + db_guard.WEB_GRACE_S) as w:
            try:
                self.conn.commit()
            except psycopg2.Error:
                if w.fired:
                    self.fired = True
                    db_guard.failed("寫入確認沒有回應")
                raise

    def rollback(self):
        if self.web is None:
            return self.conn.rollback()
        with db_guard.watch(self.conn, db_guard.WEB_PING_S):
            self.conn.rollback()


def _close_cursor(cur):
    try:
        cur.close()
    except Exception:
        pass


def _web_gate():
    """網頁請求要用資料庫時的查詢上限（秒）；不是網頁請求、或租約／推播去重等關鍵路徑回 None（不設限）。
    剛確認資料庫沒有回應、或同一個請求前面已經有查詢逾時／連不上：直接拋 OperationalError，不再陪等。"""
    web = db_guard.web_limits()
    must = getattr(_STMT_TLS, "must", False)         # 安全寫入：一定試一次，只套單次上限（見 must_try）
    if getattr(_STMT_TLS, "critical", False):
        # 關鍵路徑不設限；唯一例外：網頁請求裡、而且這個請求剛確認過資料庫用不了 → 立刻走原本的「資料庫出錯」分支
        # （租約＝error、推播去重＝放行），結果和再等 10 秒開連線一樣，只是不占著網頁執行緒。排程不會走到這裡。
        if web is not None and not must and db_guard.request_gave_up():
            raise psycopg2.OperationalError("資料庫暫時沒有回應，稍後再試")
        return None
    if web is not None and not must and (db_guard.request_gave_up() or db_guard.refuse_now()):
        db_guard.mark_down()
        raise psycopg2.OperationalError("資料庫暫時沒有回應，稍後再試")
    return web


def _checkin(c, broken: bool):
    import time as _t
    ok = (not broken and not c.closed and
          c.info.transaction_status == psycopg2.extensions.TRANSACTION_STATUS_IDLE)
    with _pool_cv:
        if _conn_pid.get(id(c), os.getpid()) != os.getpid():
            _conn_pid.pop(id(c), None)
            _inherited.append(c)                    # fork 前借出、在子程序歸還：不放進子程序的池、不關（會切斷父程序那條）、不算額度
            return
        if ok and len(_idle) < PG_POOL_MAX and not (PG_MAX_OPEN and _open_n > PG_MAX_OPEN):
            _idle.append((c, _t.time()))            # 關鍵路徑超開的連線（_open_n 超過上限）歸還時關掉，池回到上限內（Codex 12/06）
            _pool_cv.notify()
            return
    _discard(c)


class StateStore:
    def __init__(self):
        # ★ 2026-11-29 資料源備援總檢查 A7：最後一次「讀取失敗」的時間。讀取失敗時多數函式回空清單或 0（呼叫端相容），
        # API 以此判斷本次回應是否含「讀不到」的假空值，讓前端顯示「資料庫暫時無法讀取」而不是把 0 當真。
        self.last_read_error_at = 0.0
        if not USE_PG:
            os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        self._init_db()

    def _read_failed(self):
        import time as _t
        if getattr(_STMT_TLS, "ms", None):
            return      # 2026-12-04：維運中心（有查詢上限）讀不到只顯示在它自己的卡片，不讓並行的首頁誤判資料庫故障
        self.last_read_error_at = _t.time()

    @contextmanager
    def _conn(self):
        if USE_PG:
            # ★ 2026-11-29 機構級審查：加連線逾時與 TCP keepalive。原本無任何逾時，DB 網路停滯時
            # connect() 會無限等待，卡到 gunicorn 120s 逾時把唯一 worker 殺掉（全站中斷）。
            # 10 秒遠大於 Render 內網正常連線時間（<1 秒）；不設 statement_timeout，避免砍掉合法的批次寫入。
            # ★ 2026-12-03：改從連線池取用（見 _checkout），用完 commit/rollback 後放回；連線壞了就丟掉不放回。
            # ★ 2026-12-27 穩定度：網頁請求另有連線與查詢上限（db_guard），剛用過的連線不重複做存活檢查（_checkout）。
            web = _web_gate()
            try:
                tx = _PgTx(web)
            except Exception as e:
                if db_guard.is_down_error(e):
                    db_guard.mark_down()
                raise
            _pid0 = os.getpid()
            broken = False
            try:
                yield _CursorShim(tx.open_cursor(), True, tx)    # F-02：建立 cursor 失敗也要經過下面的清理，連線額度才不會漏掉
                if os.getpid() == _pid0:            # fork 後的子程序不對父程序的連線送 commit／rollback
                    tx.commit()
            except BaseException as e:
                if isinstance(e, (psycopg2.OperationalError, psycopg2.InterfaceError)) and \
                        not isinstance(e, psycopg2.extensions.QueryCanceledError):
                    broken = True       # 查詢逾時被取消：下面 rollback 成功就能放回池，失敗才丟
                    db_guard.mark_down()
                if tx.conn is not None:             # None：換連線時就連不上，已經沒有連線要收
                    try:
                        if os.getpid() == _pid0:
                            tx.rollback()
                    except Exception:
                        broken = True
                raise
            finally:
                if tx.cur is None:
                    broken = True
                else:
                    try:
                        tx.cur.close()
                    except Exception:
                        broken = True
                if tx.conn is not None:
                    _checkin(tx.conn, broken or tx.fired)
        else:
            raw_conn = sqlite3.connect(DB_PATH, check_same_thread=False)
            raw_conn.row_factory = sqlite3.Row
            try:
                with raw_conn:
                    yield _CursorShim(raw_conn, False)
            finally:
                raw_conn.close()

    def _init_db(self):
        """開機建表。★ 2026-12-27：資料庫剛好在重啟或維護時，原本第一次連不上就讓整個程序結束，平台再重開、再失敗，
        站台要多等好幾輪。改成有限次數重試（間隔 1、2、4、8 秒…，總共約 DB_BOOT_RETRY_S 秒）；期限內仍不通才照舊拋出、結束程序。
        重試期間本程序還沒開始服務，不會有「沒有資料庫卻回應正常」的情況。建表語法全部是 IF NOT EXISTS，重跑不影響資料。"""
        if not USE_PG:
            return self._init_db_once()
        import time as _t
        t0, n = db_guard.boot_started(), 0          # 整個程序只有一份期限：重新匯入本模組不會再等一輪
        while True:
            n += 1
            _STMT_TLS.connect_s = 5                 # 重試期間單次連線別等太久
            try:
                self._init_db_once()
                if n > 1:
                    logger.warning(f"開機：資料庫已連上（第 {n} 次，等了 {_t.monotonic() - t0:.0f} 秒）")
                return
            except psycopg2.Error as e:
                spent = _t.monotonic() - t0
                wait = min(8.0, 2.0 ** (n - 1))
                if not _db_not_ready(e):
                    raise                           # 語法、權限等錯誤：重試沒有用，照舊立刻失敗
                if spent + wait > DB_BOOT_RETRY_S:
                    logger.critical(f"開機失敗：資料庫連不上（試了 {n} 次、共 {spent:.0f} 秒，{type(e).__name__}）。"
                                    "本程序結束，由平台重新啟動；請確認資料庫服務是否正常")
                    raise
                logger.error(f"開機：資料庫還連不上（第 {n} 次，{type(e).__name__}），{wait:.0f} 秒後再試，"
                             f"最多共 {DB_BOOT_RETRY_S} 秒")
            finally:
                _STMT_TLS.connect_s = None
            _t.sleep(wait)

    def _init_db_once(self):
        with _no_lock_timeout():                    # F-02：啟動建表／加欄位維持原本的等鎖行為
            self._init_db_inner()

    def _init_db_inner(self):
        if USE_PG:
            ddl = """
                CREATE TABLE IF NOT EXISTS ohlcv_bars (
                    ticker TEXT, tf_key TEXT, bar_date TEXT,
                    open REAL, high REAL, low REAL, close REAL, volume BIGINT,
                    updated_at TEXT,
                    is_final INTEGER, session TEXT, source TEXT, source_time TEXT,
                    PRIMARY KEY (ticker, tf_key, bar_date)
                );
                DROP INDEX IF EXISTS idx_ohlcv_ticker_tf;   -- 2026-11-17：與主鍵完全相同的重複索引，白占空間（資料庫 1GB 爆滿事件）
                CREATE TABLE IF NOT EXISTS monthly_revenue_history (
                    ticker TEXT, period TEXT, yoy_pct REAL, mom_pct REAL, market TEXT,
                    updated_at TEXT,
                    PRIMARY KEY (ticker, period)
                );
                CREATE INDEX IF NOT EXISTS idx_rev_hist_ticker ON monthly_revenue_history(ticker, period);
                CREATE TABLE IF NOT EXISTS margin_chg_daily_history (
                    bar_date TEXT PRIMARY KEY, balance BIGINT, chg_pct REAL, updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS inst_daily (
                    trade_date TEXT, code TEXT, name TEXT,
                    foreign_net INTEGER, trust_net INTEGER, total_net INTEGER,
                    PRIMARY KEY (trade_date, code)
                );
                CREATE INDEX IF NOT EXISTS idx_inst_daily_code ON inst_daily(code, trade_date);
                CREATE TABLE IF NOT EXISTS quarterly_margin_snapshot (
                    code TEXT, period TEXT, gross_margin_pct REAL, operating_margin_pct REAL,
                    updated_at TEXT,
                    PRIMARY KEY (code, period)
                );
                CREATE TABLE IF NOT EXISTS signals (
                    id            TEXT PRIMARY KEY,
                    ticker        TEXT, code TEXT, name TEXT, sector TEXT,
                    direction     TEXT, score REAL, grade TEXT,
                    current_price REAL, entry_price REAL,
                    stop_loss     REAL, tp1 REAL, tp2 REAL, tp3 REAL,
                    sl_pct        REAL, tp1_pct REAL, tp2_pct REAL,
                    suggested_lots INTEGER, risk_twd REAL, risk_pct REAL,
                    position_value REAL, roundtrip_cost REAL,
                    vol_ratio     REAL, adx_value REAL, rsi_value REAL,
                    inst_signal   TEXT, weekly_bias TEXT,
                    reason_brief  TEXT, reason_full TEXT,
                    result        TEXT DEFAULT 'pending',
                    close_price   REAL, pnl_twd REAL DEFAULT 0, pnl_pct REAL DEFAULT 0,
                    status        TEXT DEFAULT 'active',
                    generated_at  TEXT, closed_at TEXT, raw_json TEXT
                );
                CREATE TABLE IF NOT EXISTS scan_history (
                    id            SERIAL PRIMARY KEY,
                    scan_date     TEXT, scanned INTEGER, signals_found INTEGER,
                    signals_sent  INTEGER, duration_min REAL, errors INTEGER, created_at TEXT,
                    run_id        TEXT, errors_detail TEXT
                );
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY, value TEXT, updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS subscribers (
                    chat_id TEXT PRIMARY KEY, tier TEXT, added_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_signals_ticker  ON signals(ticker);
                CREATE INDEX IF NOT EXISTS idx_signals_date    ON signals(generated_at);
                CREATE INDEX IF NOT EXISTS idx_signals_status  ON signals(status);
            """
        else:
            ddl = """
                CREATE TABLE IF NOT EXISTS ohlcv_bars (
                    ticker TEXT, tf_key TEXT, bar_date TEXT,
                    open REAL, high REAL, low REAL, close REAL, volume INTEGER,
                    updated_at TEXT,
                    is_final INTEGER, session TEXT, source TEXT, source_time TEXT,
                    PRIMARY KEY (ticker, tf_key, bar_date)
                );
                DROP INDEX IF EXISTS idx_ohlcv_ticker_tf;   -- 2026-11-17：與主鍵完全相同的重複索引，白占空間（資料庫 1GB 爆滿事件）
                CREATE TABLE IF NOT EXISTS monthly_revenue_history (
                    ticker TEXT, period TEXT, yoy_pct REAL, mom_pct REAL, market TEXT,
                    updated_at TEXT,
                    PRIMARY KEY (ticker, period)
                );
                CREATE INDEX IF NOT EXISTS idx_rev_hist_ticker ON monthly_revenue_history(ticker, period);
                CREATE TABLE IF NOT EXISTS margin_chg_daily_history (
                    bar_date TEXT PRIMARY KEY, balance INTEGER, chg_pct REAL, updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS inst_daily (
                    trade_date TEXT, code TEXT, name TEXT,
                    foreign_net INTEGER, trust_net INTEGER, total_net INTEGER,
                    PRIMARY KEY (trade_date, code)
                );
                CREATE INDEX IF NOT EXISTS idx_inst_daily_code ON inst_daily(code, trade_date);
                CREATE TABLE IF NOT EXISTS quarterly_margin_snapshot (
                    code TEXT, period TEXT, gross_margin_pct REAL, operating_margin_pct REAL,
                    updated_at TEXT,
                    PRIMARY KEY (code, period)
                );
                CREATE TABLE IF NOT EXISTS signals (
                    id            TEXT PRIMARY KEY,
                    ticker        TEXT, code TEXT, name TEXT, sector TEXT,
                    direction     TEXT, score REAL, grade TEXT,
                    current_price REAL, entry_price REAL,
                    stop_loss     REAL, tp1 REAL, tp2 REAL, tp3 REAL,
                    sl_pct        REAL, tp1_pct REAL, tp2_pct REAL,
                    suggested_lots INTEGER, risk_twd REAL, risk_pct REAL,
                    position_value REAL, roundtrip_cost REAL,
                    vol_ratio     REAL, adx_value REAL, rsi_value REAL,
                    inst_signal   TEXT, weekly_bias TEXT,
                    reason_brief  TEXT, reason_full TEXT,
                    result        TEXT DEFAULT 'pending',
                    close_price   REAL, pnl_twd REAL DEFAULT 0, pnl_pct REAL DEFAULT 0,
                    status        TEXT DEFAULT 'active',
                    generated_at  TEXT, closed_at TEXT, raw_json TEXT
                );
                CREATE TABLE IF NOT EXISTS scan_history (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    scan_date     TEXT, scanned INTEGER, signals_found INTEGER,
                    signals_sent  INTEGER, duration_min REAL, errors INTEGER, created_at TEXT,
                    run_id        TEXT, errors_detail TEXT
                );
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY, value TEXT, updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS subscribers (
                    chat_id TEXT PRIMARY KEY, tier TEXT, added_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_signals_ticker  ON signals(ticker);
                CREATE INDEX IF NOT EXISTS idx_signals_date    ON signals(generated_at);
                CREATE INDEX IF NOT EXISTS idx_signals_status  ON signals(status);
            """
        with self._conn() as conn:
            conn.executescript(ddl)
        # ★ 新增：2026-10-05——使用者回報「今日訊號 TG 有推、網頁卻什麼都沒有，
        # 觀察清單跟通知也是空的」。根因：(1) 通知只送去 Telegram，網頁端沒有任何
        # 地方記錄過；(2) 觀察清單只存在瀏覽器 localStorage，換裝置/清快取就消失，
        # 後端完全不知道。這裡新增兩張持久化表（Postgres/SQLite 雙後端），讓網頁
        # 通知中心與觀察清單跟 TG 推播共用同一份後端事實來源。
        if USE_PG:
            extra_ddl = """
                CREATE TABLE IF NOT EXISTS events (
                    id SERIAL PRIMARY KEY, ts TEXT, kind TEXT, title TEXT, body TEXT, ticker TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
                DROP INDEX IF EXISTS idx_events_public_ts;
                CREATE INDEX IF NOT EXISTS idx_events_market_ts ON events(ts DESC, id DESC) WHERE (kind = 'market');
                CREATE TABLE IF NOT EXISTS watchlist (
                    ticker TEXT PRIMARY KEY, code TEXT, name TEXT, note TEXT, added_at TEXT
                );
            """
        else:
            extra_ddl = """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, kind TEXT, title TEXT, body TEXT, ticker TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
                DROP INDEX IF EXISTS idx_events_public_ts;
                CREATE INDEX IF NOT EXISTS idx_events_market_ts ON events(ts DESC, id DESC) WHERE (kind = 'market');
                CREATE TABLE IF NOT EXISTS watchlist (
                    ticker TEXT PRIMARY KEY, code TEXT, name TEXT, note TEXT, added_at TEXT
                );
            """
        try:
            with self._conn() as conn:
                conn.executescript(extra_ddl)
        except Exception as e:
            logger.warning(f"建立 events/watchlist 表失敗（不影響其餘功能）: {e}")
        # W10b（12/06 複審 #3）：站主報告嚴格閘門的表在啟動時預先建立，使用時不跑 DDL；
        # 只有啟動當下建表失敗（資料庫暫時連不上）時，第一次使用才補建一次。
        try:
            self._ensure_gate()
        except Exception as e:
            logger.warning(f"建立 notice_gate 表失敗（第一次使用時再試）: {e}")
        # 2026-12-20 D05：AI 用量事件表在啟動時建立（請求路徑不跑 DDL）；啟動當下失敗才在使用時補建（最多每 10 分鐘一次）。
        try:
            self._ensure_llm_usage_events()
        except Exception as e:
            logger.warning(f"建立 llm_usage_events 表失敗（使用時再試）: {e}")
        # ★ 新增：2026-09-16——回應三方AI交叉比對（Perplexity/ChatGPT/Gemini）中
        # ChatGPT提出的建議：訊號的「參考價位」（產生訊號當下的價格，即現有的
        # entry_price/current_price欄位）跟「使用者實際成交價」目前是同一個概念，
        # 完全沒有欄位可以承載後者，導致B4（滑價未被評估）長期想做的「用真實
        # 成交價校正滑價估計」永遠無法真正開始——這裡加一個新欄位承接使用者
        # 之後透過Telegram /fill 指令回報的實際成交價，現有表格已經在正式環境
        # 運作過、不能用 DROP TABLE 重建，所以用 ALTER TABLE ADD COLUMN 做
        # 遷移，且對「這個欄位是不是已經加過」做防呆（見 _migrate_add_column），
        # 避免每次啟動都重複執行或在欄位已存在時噴錯。
        self._migrate_add_column("signals", "actual_entry_price", "REAL")
        # ★ 新增：2026-09-28——使用者驗證台灣50數據時發現：TWSE 季報 API 的
        # 營收/毛利/營業利益欄位是「累計數」（今年至該季為止的加總），不是
        # 單季數字（拿台積電比對法說會公布的單季毛利率67.7%，系統算出來是
        # 67.03%，量級對得上「累計」而非「單季」）。原本的季度趨勢比對是直接
        # 拿累計數的毛利率相減，Q2 vs Q1 還好，但 Q3 vs Q2 這種比較會被「多
        # 一季累計進去」稀釋，嚴謹度不夠。修正做法：多存「累計原始數字」
        # （營收/毛利/營業利益，不是比率），下次比較時用「這一季累計 減去
        # 上一季累計」反推出真正的單季數字，同年度內quarter==1不用減（本身
        # 就是單季）。這裡用 ALTER TABLE ADD COLUMN 遷移，理由跟上面
        # actual_entry_price 一樣——正式環境已經在跑，不能 DROP TABLE 重建。
        # ★ 2026-11-12 scan_run_id 綁定（LIVE07 完整版，資料契約缺口補齊）：
        # scan_history 記每次掃描的 run_id；signals 的 scan_run_id 走 raw_json（save_signal 全量
        # 序列化）免遷移、讀取時由 get_recent_signals 提取。舊列 run_id 為 NULL＝誠實的「無紀錄」。
        self._migrate_add_column("scan_history", "run_id", "TEXT")
        # ★ 2026-11-12 掃描錯誤逐類別明細（LIVE14 缺口補齊）：JSON（timeout/exception/by_exc/by_market/tickers）
        self._migrate_add_column("scan_history", "errors_detail", "TEXT")
        # ★ 2026-11-12 逐棒資料契約階段 1（LIVE10 缺口，使用者核准「按上面方案進行」）：
        # ohlcv_bars 每根 K 棒記 is_final（1=定案收盤、0=暫定/未收盤、NULL=舊列無紀錄不回填）、
        # session（regular/intraday）、source（yfinance/官方/finmind，語意＝最後寫入來源）、
        # source_time（該來源取得時點，台北 ISO）。
        self._migrate_add_column("ohlcv_bars", "is_final", "INTEGER")
        self._migrate_add_column("ohlcv_bars", "session", "TEXT")
        self._migrate_add_column("ohlcv_bars", "source", "TEXT")
        self._migrate_add_column("ohlcv_bars", "source_time", "TEXT")
        self._migrate_add_column("quarterly_margin_snapshot", "cum_revenue", "REAL")
        self._migrate_add_column("quarterly_margin_snapshot", "cum_gross_profit", "REAL")
        self._migrate_add_column("quarterly_margin_snapshot", "cum_operating_income", "REAL")
        self._migrate_add_column("quarterly_margin_snapshot", "cum_net_income", "REAL")   # STRAT-1203-FINGROWTH
        self._migrate_add_column("inst_daily", "dealer_net", "INTEGER")                   # 12/27：股數相減後換算的張數（inst_dealer）
        self._ensure_signal_session_key()          # 2026-12-06 F-05：失敗只記錄，不影響啟動
        logger.info(f"資料庫初始化：{'Postgres（持久化）' if USE_PG else DB_PATH}")

    # ── 訊號業務唯一鍵（2026-12-06 F-05／SYS-03，站主核准）──
    # signals 的 id＝代號＋方向＋時間戳，兩台各寫一筆時 id 不同、主鍵擋不住。加 target_session 欄位（這筆訊號給哪個
    # 交易日進場）與部分唯一索引 (ticker, direction, target_session)：同一個進場日同一檔同方向只能有一筆。
    # 加法式遷移：舊資料 target_session 為 NULL，不在索引範圍內，不回填、不改寫。
    # 遷移失敗（例如鎖等待逾時）只記錄、不讓服務起不來；欄位沒加成功時 save_signal 照舊寫入（不帶此欄），
    # 之後每 10 分鐘最多重試一次。
    _sig_ts_col = False          # target_session 欄位已確認存在
    _sig_ts_uq = False           # 唯一索引已確認存在
    _sig_ts_try_at = 0.0
    SIGNAL_SESSION_INDEX = "uq_signals_ticker_dir_session"

    def _ensure_signal_session_key(self) -> bool:
        import time as _t
        self._sig_ts_try_at = _t.time()
        if not self._sig_ts_col:
            try:
                with self._conn() as conn:
                    if USE_PG:
                        conn.execute("SET LOCAL lock_timeout = '5s'")   # 舊實例長交易占鎖時不卡住開機
                        has = conn.execute("SELECT 1 AS x FROM information_schema.columns WHERE table_name='signals' "
                                           "AND column_name='target_session'").fetchone()
                        if not has:
                            conn.execute("ALTER TABLE signals ADD COLUMN IF NOT EXISTS target_session TEXT")
                    else:
                        cols = {r["name"] for r in conn.execute("PRAGMA table_info(signals)").fetchall()}
                        if "target_session" not in cols:
                            conn.execute("ALTER TABLE signals ADD COLUMN target_session TEXT")
                self._sig_ts_col = True
            except Exception as e:
                logger.error(f"signals.target_session 欄位遷移失敗（照常服務，訊號暫不帶業務唯一鍵）: {e}")
                return False
        if not self._sig_ts_uq:
            try:
                with self._conn() as conn:
                    if USE_PG:
                        conn.execute("SET LOCAL lock_timeout = '5s'")
                    conn.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {self.SIGNAL_SESSION_INDEX} "
                                 "ON signals(ticker, direction, target_session) WHERE target_session IS NOT NULL")
                self._sig_ts_uq = True
            except Exception as e:
                logger.error(f"signals 業務唯一索引建立失敗（照常服務，重複入帳防護暫缺）: {e}")
                return False
        return True

    def signal_session_key_ready(self) -> bool:
        """唯一鍵（欄位＋索引）是否已就緒；沒就緒時最多每 10 分鐘重試一次遷移。"""
        import time as _t
        if not (self._sig_ts_col and self._sig_ts_uq) and _t.time() - self._sig_ts_try_at >= 600:
            self._ensure_signal_session_key()
        return bool(self._sig_ts_col and self._sig_ts_uq)

    def _legacy_session_dup(self, conn, sig: Dict, ts: str) -> bool:
        """近 5 天內、target_session 為 NULL（舊版程式寫入，或本機遷移未完成時寫入）但 raw_json 記載同一進場日的
        同檔同方向訊號（不同 id）。欄位還沒加上時不能引用 target_session（Codex R3#1：否則所有入帳都失敗）。"""
        since = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
        null_cond = "AND target_session IS NULL " if self._sig_ts_col else ""
        row = conn.execute("SELECT id FROM signals WHERE ticker=? AND direction=? " + null_cond +
                           "AND generated_at>=? AND id<>? AND raw_json LIKE ?",
                           (sig.get("ticker"), sig.get("direction"), since, sig.get("id"),
                            f'%"target_session": "{ts}"%')).fetchone()
        return bool(row)

    def signal_session_taken(self, sig: Dict) -> Optional[bool]:
        """同一個進場日、同一檔、同方向是否已有「別的 id」的訊號入帳（另一台已寫入）。讀不到回 None。"""
        ts = _valid_session(sig.get("target_session"))
        if not ts:
            return False
        try:
            with self._conn() as conn:
                row = None
                if self._sig_ts_col:
                    row = conn.execute("SELECT id FROM signals WHERE ticker=? AND direction=? AND target_session=? AND id<>?",
                                       (sig.get("ticker"), sig.get("direction"), ts, sig.get("id"))).fetchone()
                return bool(row) or self._legacy_session_dup(conn, sig, ts)
        except Exception as e:
            logger.warning(f"signal_session_taken: {e}")
            return None

    def existing_signal_ids(self, ids: List[str]):
        """回傳 ("ok", 已存在的 id 集合) 或 ("error", set())。NEW-04 備援續做時判斷哪些已入帳（不重複入帳）。"""
        ids = [str(i) for i in ids or [] if i]
        if not ids:
            return ("ok", set())
        try:
            with self._conn() as conn:
                rows = conn.execute(f"SELECT id FROM signals WHERE id IN ({','.join(['?'] * len(ids))})", tuple(ids)).fetchall()
            return ("ok", {r["id"] for r in rows})
        except Exception as e:
            self._read_failed()
            logger.warning(f"existing_signal_ids: {e}")
            return ("error", set())

    def _migrate_add_column(self, table: str, column: str, coltype: str):
        try:
            with self._conn() as conn:
                if USE_PG:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {coltype}")
                else:
                    existing = conn.execute(f"PRAGMA table_info({table})").fetchall()
                    col_names = {row["name"] for row in existing}
                    if column not in col_names:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}")
        except Exception as e:
            logger.warning(f"_migrate_add_column({table}.{column}): {e}")

    # ── 訊號 ──
    def save_signal(self, sig: Dict) -> bool:
        """寫入一筆正式訊號；回傳是否成功。★ 2026-12-06 F-05：帶 target_session（業務唯一鍵）；同一進場日同檔同方向
        已有別的 id 時寫入被唯一索引擋下、回 False（呼叫端用 signal_session_taken 分辨「另一台已寫入」與資料庫故障）。
        SQLite 由 INSERT OR REPLACE 改為 ON CONFLICT(id) DO UPDATE：REPLACE 遇到唯一索引衝突會刪掉別人那筆再寫入，
        等於讓兩台都「成功」。"""
        try:
            cols = ("id,ticker,code,name,sector,direction,score,grade,"
                    "current_price,entry_price,stop_loss,tp1,tp2,tp3,"
                    "sl_pct,tp1_pct,tp2_pct,suggested_lots,risk_twd,risk_pct,"
                    "position_value,roundtrip_cost,vol_ratio,adx_value,rsi_value,"
                    "inst_signal,weekly_bias,reason_brief,reason_full,"
                    "result,close_price,pnl_twd,status,generated_at,raw_json")
            # 只有唯一索引已就緒才寫 target_session：索引還沒建好時寫進去的重複值會讓之後的建索引永遠失敗（Codex R1#6）
            with_ts = self.signal_session_key_ready()
            chk_ts = _valid_session(sig.get("target_session"))
            ts = chk_ts if with_ts else None
            if with_ts:
                cols += ",target_session"
            col_list = cols.split(",")
            update_clause = ",".join(f"{c}=excluded.{c}" for c in col_list if c != "id")
            sql = (f"INSERT INTO signals ({cols}) VALUES ({','.join(['?']*len(col_list))}) "
                   f"ON CONFLICT (id) DO UPDATE SET {update_clause}")
            extra = (ts,) if with_ts else ()
            with self._conn() as conn:
                if chk_ts and self._legacy_session_dup(conn, sig, chk_ts):
                    # 部署交接時舊版程式寫入的訊號不帶 target_session（NULL 不受索引限制）：同進場日同檔同方向已有
                    # 舊版那筆就不再寫（Codex R1#1）。遷移尚未完成（本機也寫 NULL）時同樣靠這道檢查擋重複（Codex R2#10）
                    logger.warning(f"save_signal {sig.get('id')}: 舊版實例已寫入同一進場日同檔同方向的訊號，不重複入帳")
                    return False
                conn.execute(sql, (
                    sig["id"],sig["ticker"],sig.get("code",""),sig["name"],sig.get("sector",""),
                    sig["direction"],sig["score"],sig.get("grade",""),
                    sig["current_price"],sig["entry_price"],sig["stop_loss"],
                    sig["tp1"],sig.get("tp2",0),sig.get("tp3",0),
                    sig.get("sl_pct",0),sig.get("tp1_pct",0),sig.get("tp2_pct",0),
                    _save_shares(sig),sig.get("risk_twd",0),sig.get("risk_pct",0),
                    sig.get("position_value",0),sig.get("roundtrip_cost",0),
                    sig.get("vol_ratio",1),sig.get("adx_value",0),sig.get("rsi_value",50),
                    sig.get("inst_signal",""),sig.get("weekly_bias",""),
                    sig.get("reason_brief",""),sig.get("reason_full",""),
                    sig.get("result","pending"),sig.get("close_price"),
                    sig.get("pnl_twd",0),sig.get("status","active"),
                    sig.get("generated_at",datetime.now(timezone.utc).isoformat()),
                    json.dumps({**sig, **_champion_provenance()},ensure_ascii=False),
                ) + extra)
            return True
        except Exception as e:
            if self.SIGNAL_SESSION_INDEX in str(e) or "UNIQUE constraint failed: signals.ticker" in str(e) \
                    or getattr(e, "pgcode", None) == "23505":
                logger.warning(f"save_signal {sig.get('id')}: 同一進場日同檔同方向已有另一筆訊號（業務唯一鍵擋下，不重複入帳）")
                return False
            logger.error(f"save_signal {sig.get('id')}: {e}"); return False

    def update_signal_result(self, sig_id: str, result: str,
                              close_price: float, pnl_twd: float, pnl_pct: float = 0, exit_date: Optional[str] = None,
                              exit_estimated=False, closed_at: Optional[str] = None) -> bool:
        """結案寫入。★ 2026-12-02（Codex 第 5 輪）：只允許「尚未結案 → closed」，回傳是否真的取得結案權；
        兩個掃描實例同時結算同一筆時，只有一個會成功，另一個不可再記虧損、發事件或覆寫損益與出場日。
        closed_at（UTC ISO）：★ 2026-12-06 F-03——呼叫端先產生結案時間，同一個值也交給 record_signal_loss，
        讓 signals 表與每日虧損紀錄把同一筆虧損歸到同一個台北日期；沒給就用現在時間（行為與舊版相同）。"""
        try:
            with self._conn() as conn:
                cur = conn.execute("""
                    UPDATE signals SET result=?,close_price=?,pnl_twd=?,pnl_pct=?,
                    status='closed',closed_at=? WHERE id=? AND (status IS NULL OR status<>'closed')
                """, (result,close_price,pnl_twd,pnl_pct,closed_at or datetime.now(timezone.utc).isoformat(),sig_id))
                if not getattr(cur, "rowcount", 0):
                    return False
                if exit_date:
                    # ★ 2026-12-02（Codex 第 4 輪）：closed_at 是寫入時間、不是實際出場日。實際出場日（模擬結算的
                    # K 棒日期）存進 raw_json.exit_date，供個股日 K 標示結案位置；不改資料表結構
                    row = conn.execute("SELECT raw_json FROM signals WHERE id=?", (sig_id,)).fetchone()
                    try:
                        raw = json.loads((row["raw_json"] if row else None) or "{}")
                    except Exception:
                        raw = None                           # 格式異常：保留原文，不整欄覆寫
                    if isinstance(raw, dict):
                        raw["exit_date"] = str(exit_date)[:10]
                        # ★ 2026-12-31 B5／B6：記下這次結算用的成本版本；沒有這個欄位＝12/31 以前的算法。已結案的不回填
                        import costs
                        raw["cost_version"] = costs.COST_VERSION
                        if exit_estimated:
                            # 估算結算的原因："stale"＝資料停更、"locked"＝有行情但一價鎖死無法成交（舊呼叫傳 True＝stale）
                            raw["exit_estimated"] = exit_estimated if isinstance(exit_estimated, str) else "stale"
                        conn.execute("UPDATE signals SET raw_json=? WHERE id=?", (json.dumps(raw, ensure_ascii=False), sig_id))
                    else:
                        logger.warning(f"update_signal_result {sig_id}: raw_json 不是物件，保留原文、不寫出場日")
            return True
        except Exception as e:
            logger.error(f"update_signal_result: {e}")
            return False

    def mark_signal_unfilled(self, sig_id, reason: str, fill_open=None, bar_date=None) -> bool:
        """★ 2026-12-03（使用者核准 STRAT-1203-UNFILLED）：進場當日買不到或計畫已失效（鎖漲停、開盤已越過目標 1、
        開盤已穿過停損）＝未成交。status='unresolved'、result='unfilled'，離開所有績效統計（統計只看 status='closed'），
        與回測 _bt_fill_valid、影子 unfilled_limit 同一規則。只處理仍未結案的訊號；回傳是否真的寫入。"""
        try:
            with self._conn() as conn:
                cur = conn.execute(
                    "UPDATE signals SET status='unresolved', result='unfilled', pnl_twd=0, pnl_pct=0, closed_at=? "
                    "WHERE id=? AND status='active' AND result='pending'",
                    (datetime.now(timezone.utc).isoformat(), sig_id))
                if not getattr(cur, "rowcount", 0):
                    return False
                row = conn.execute("SELECT raw_json FROM signals WHERE id=?", (sig_id,)).fetchone()
                try:
                    raw = json.loads((row["raw_json"] if row else None) or "{}")
                except Exception:
                    raw = None
                if isinstance(raw, dict):
                    raw["unfilled_reason"] = str(reason)[:120]
                    if fill_open is not None:
                        raw["unfilled_open"] = round(float(fill_open), 4)
                    if bar_date:
                        raw["unfilled_date"] = str(bar_date)[:10]
                    conn.execute("UPDATE signals SET raw_json=? WHERE id=?", (json.dumps(raw, ensure_ascii=False), sig_id))
            return True
        except Exception as e:
            logger.error(f"mark_signal_unfilled: {e}")
            return False

    def get_recent_signals(self, limit: int = 20, days_back: int = 30, strict: bool = False) -> List[Dict]:
        try:
            cutoff = (datetime.now(timezone.utc)-timedelta(days=days_back)).isoformat()
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM signals WHERE generated_at>=? ORDER BY generated_at DESC LIMIT ?",
                    (cutoff,limit)
                ).fetchall()
            return self._decorate_signal_rows(rows)
        except Exception as e:
            self._read_failed()
            logger.error(f"get_recent_signals: {e}")
            if strict:          # 12/05：持倉頁要分辨「沒有紀錄」與「讀不到」
                raise
            return []

    def get_open_signals(self, limit: int = 200, strict: bool = False) -> List[Dict]:
        """★ 2026-12-03（策略稽核 P0-1）：未平倉訊號（status='active' AND result='pending'），不設日期窗。
        持有期 60 天（signal_expire_days），原本持倉頁從「近 30 天」撈，超過 30 天的持倉會從頁面消失，
        但風控閘門（read_pending_signals）仍計入 → 會員看到 0 檔持倉卻被告知持倉已滿。"""
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM signals WHERE status='active' AND result='pending' "
                    "ORDER BY generated_at DESC LIMIT ?",
                    (limit,)
                ).fetchall()
            return self._decorate_signal_rows(rows)
        except Exception as e:
            self._read_failed()
            logger.error(f"get_open_signals: {e}")
            if strict:          # 12/05：呼叫端要分辨「沒有持倉」與「讀不到」（例如組合風險面板）
                raise
            return []

    def _decorate_signal_rows(self, rows) -> List[Dict]:
        out = [with_share_units(normalize_legacy_inst_signal(dict(r))) for r in rows]
        # ★ 2026-11-12 scan_run_id 血緣：落盤走 raw_json（save_signal 全量序列化），讀取時輕量
        # 提取這一個鍵供前端批次綁定；舊訊號 raw_json 無此鍵＝None（誠實的「無紀錄」，不補）。
        for r in out:
            try:
                _rj = json.loads(r.get("raw_json") or "{}") or {}
            except Exception:
                _rj = {}
            r["scan_run_id"] = _rj.get("scan_run_id")
            # ★ 2026-12-02 U2 [11]：發布方式（08:20 定案／08:55 備援／盤後）與進場日，前端訊號卡標示用；舊資料無此鍵＝None
            r["scan_slot"] = _rj.get("scan_slot")
            r["target_session"] = _rj.get("target_session")
        return out

    # ★ 新增：2026-09-29——使用者回報兩個相關 bug：(1) 績效分析頁「總交易 6」
    # 跟下面列出的約19筆對不起來、(2) 交易歷史頁顯示「尚無記錄」但績效頁明明
    # 有交易資料。根因是同一個：get_performance_summary() 的 "total" 是
    # COUNT(*) WHERE status='closed'（只算已平倉），但底下塞給前端表格的
    # "recent_trades" 卻是呼叫 get_recent_signals()，那支函式完全不看 status，
    # 抓的是「近30天所有產生過的訊號」（active／pending／closed 都算在內）
    # ——兩個數字從來就不是同一個母體，對不起來是必然的；而 dashboard.html
    # 的「交易歷史」頁更誇張，直接讀的是 _state.active_signals（今日訊號用的
    # 「目前有效訊號」清單），跟「歷史」兩個字完全無關，沒有未平倉訊號時自然
    # 顯示「尚無記錄」，即使資料庫裡已經累積了一堆已平倉交易。
    # 這裡補一個明確只回傳「已平倉」交易、依平倉時間排序的函式，讓績效頁的
    # KPI（closed 筆數）跟底下列表用同一個母體，交易歷史頁也改抓這裡（見
    # app.py /api/performance 的呼叫端與 dashboard.html renderHistory()）。
    def read_closed_trades(self, limit: int = 100):
        """★ 2026-12-26 S05：回傳 (status, rows)，status 為 "ok" 或 "error"。「讀不到」不可當成「沒有已平倉交易」
        （模擬帳戶原本因此顯示 0 筆、0% 報酬、0% 回撤）。"""
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM signals WHERE status='closed' ORDER BY closed_at DESC LIMIT ?",
                    (limit,)
                ).fetchall()
            return "ok", [with_share_units(normalize_legacy_inst_signal(dict(r))) for r in rows]
        except Exception as e:
            logger.error(f"get_closed_trades: {e}")
            return "error", []

    def get_closed_trades(self, limit: int = 100) -> List[Dict]:
        return self.read_closed_trades(limit)[1]

    def closed_losses_by_tpe_day(self, since_date: str):
        """★ 2026-12-06 F-03（每日虧損熔斷第二來源）：自 since_date（台北日期 YYYY-MM-DD）台北午夜起「已結案」
        且虧損（pnl_twd<0）的訊號，依結案時間（closed_at，存 UTC）的台北日期加總虧損金額（正數）。
        回傳 ("ok", {台北日期: 虧損}) 或 ("error", {})——讀取失敗不可當成「沒有虧損」（呼叫端 fail-closed）。
        未成交（status='unresolved'）與進行中不計；資料庫只做粗篩（多抓一天），台北日期在 Python 端判斷。"""
        try:
            start_tpe = datetime.strptime(str(since_date)[:10], "%Y-%m-%d")
            # 台北午夜 = 前一天 16:00 UTC；再多抓 1 天，避免不同字串格式（Z／無時區）在字串比較時漏掉
            lower = (start_tpe - timedelta(hours=8) - timedelta(days=1)).strftime("%Y-%m-%d")
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT closed_at, pnl_twd FROM signals WHERE status='closed' AND pnl_twd < 0 AND closed_at >= ?",
                    (lower,)).fetchall()
        except Exception as e:
            self._read_failed()
            logger.error(f"closed_losses_by_tpe_day: {e}")
            return "error", {}
        since = str(since_date)[:10]
        out: Dict[str, float] = {}
        for r in rows:
            r = dict(r)
            d = tpe_date_of(r.get("closed_at"))
            if len(d) != 10 or d < since:
                continue
            try:
                v = abs(float(r.get("pnl_twd") or 0))
            except (TypeError, ValueError):
                continue
            out[d] = out.get(d, 0.0) + v
        return "ok", out

    # ★ 新增：2026-09-16——見上方 _init_db() 的 actual_entry_price 欄位說明。
    def record_actual_fill(self, sig_id: str, actual_price: float) -> bool:
        try:
            with self._conn() as conn:
                conn.execute("UPDATE signals SET actual_entry_price=? WHERE id=?", (actual_price, sig_id))
            return True
        except Exception as e:
            logger.error(f"record_actual_fill: {e}"); return False

    # ★ 新增：2026-10-28——依新部位規則調整追蹤中部位的股數（DB 欄位 suggested_lots 實際存股數）。
    def resize_signal(self, sig_id, shares: int, risk_twd: float, risk_pct: float, position_value: float) -> bool:
        try:
            with self._conn() as conn:
                conn.execute("UPDATE signals SET suggested_lots=?, risk_twd=?, risk_pct=?, position_value=? WHERE id=?",
                             (int(shares), float(risk_twd), float(risk_pct), float(position_value), sig_id))
            return True
        except Exception as e:
            logger.error(f"resize_signal: {e}"); return False

    def get_slippage_stats(self) -> Dict:
        """統計目前累積到的「訊號參考價 vs 使用者實際成交價」滑價資料。
        買進時，實際成交價高於參考價＝多付（正滑價）；賣出(放空)時，實際成交價
        低於參考價＝滑價。回傳的 avg_slippage_pct 是正值代表平均而言使用者的
        實際成交比訊號參考價差，負值代表平均而言比參考價好。樣本數不足前
        （建議至少30筆以上）不應該拿這個數字去改動任何風控參數，只作為觀察用。"""
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT direction, entry_price, actual_entry_price FROM signals "
                    "WHERE actual_entry_price IS NOT NULL AND entry_price IS NOT NULL AND entry_price != 0"
                ).fetchall()
            rows = [dict(r) for r in rows]
            diffs = []
            for r in rows:
                sign = 1 if r["direction"] == "buy" else -1
                diffs.append(sign * (r["actual_entry_price"] - r["entry_price"]) / r["entry_price"] * 100)
            if not diffs:
                return {"count": 0, "avg_slippage_pct": None, "note": "尚無使用者回報的實際成交價資料"}
            return {
                "count": len(diffs),
                "avg_slippage_pct": round(sum(diffs) / len(diffs), 3),
                "max_slippage_pct": round(max(diffs), 3),
                "min_slippage_pct": round(min(diffs), 3),
                "note": "樣本數<30前僅供觀察，不建議用來調整風控參數" if len(diffs) < 30 else "",
            }
        except Exception as e:
            logger.error(f"get_slippage_stats: {e}")
            return {"count": 0, "avg_slippage_pct": None, "note": "查詢失敗"}

    def get_pending_signals(self, limit: int = 500) -> List[Dict]:
        # ★ 修正：2026-09-16——原本這裡沒有 LIMIT，理論上會隨著 expire_days 從未真正
        # 被執行（見 scanner._resolve_pending_signals 新增的逾期強制平倉邏輯）而無限增長，
        # 每次掃描前的結算階段就要逐筆重新抓歷史K棒判斷停損停利，耗時隨筆數線性增加。
        # 現在 scanner.py 已經會主動把超過 signal_expire_days 天還沒觸價的訊號強制平倉，
        # 這裡的 LIMIT 是第二層保險，避免萬一結算邏輯本身出錯時筆數還是失控增長。
        return self.read_pending_signals(limit)[1]

    def read_pending_signals(self, limit: int = 500):
        """★ 2026-11-12（Q-P0-06）：回傳 (status, rows)，status 為 "ok" 或 "error"。
        get_pending_signals 讀取失敗時回空清單——對風控而言「讀不到持倉」與「沒有持倉」不可混為
        一談：前者若被當成 0 個持倉，持倉上限、資金上限、組合風險上限都會被無聲放行。需要判斷
        可交易性的呼叫端請用本函式，以便在 error 時 fail-closed。"""
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM signals WHERE status='active' AND result='pending' "
                    "ORDER BY generated_at DESC LIMIT ?",
                    (limit,)
                ).fetchall()
            return "ok", [with_share_units(dict(r)) for r in rows]
        except Exception as e:
            logger.warning(f"get_pending_signals: {e}")
            return "error", []

    # ── 績效 ──
    def closed_pnl_rows(self) -> List[Dict]:
        """★ 2026-12-09 站主回報「權益曲線不對」：曲線原本只用最近 100 筆已平倉，筆數超過 100 時起點會從中途開始、
        卻仍以全部本金起算。這裡回「全部」已平倉的損益與平倉時間（只取畫曲線要的欄位）。讀取失敗丟出例外。"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT closed_at, pnl_twd, direction, code FROM signals WHERE status='closed' AND pnl_twd IS NOT NULL"
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["research_only"] = (d.get("direction") == "sell" and str(d.get("code") or "").startswith("00"))
            out.append(d)
        return out

    @staticmethod
    def _counted_pnl_rows(rows):
        """已實現損益、資金曲線共用的同一組資料列（Codex 第 4 輪 B1）：有損益、非 ETF 放空。"""
        return [r for r in rows if not r.get("research_only") and r.get("pnl_twd") is not None]

    def realized_pnl_total(self):
        """全部已平倉的已實現損益合計（排除 ETF 放空，與績效統計同一口徑）。回 ("ok", 金額) 或 ("error", None)：
        讀取失敗不可當成 0（否則可用現金會多算或少算）。"""
        # Codex 第 4 輪 B1：與資金曲線用同一組資料列在 Python 端加總（原本 SQL 對方向／代碼為空值的處理與曲線不同）。
        try:
            return "ok", float(sum(float(r["pnl_twd"]) for r in self._counted_pnl_rows(self.closed_pnl_rows())))
        except Exception as e:
            self._read_failed()
            logger.error(f"realized_pnl_total: {e}")
            return "error", None

    def _equity_stats(self, trades):
        """由已平倉交易（排除 ETF 放空）依平倉時間累加損益，回傳 (資金曲線, 最大回撤%, Sharpe)。
        起始資金用 ACCOUNT_BALANCE_TWD；樣本不足 10 筆時 Sharpe 不算（回 None），避免誤導。"""
        try:
            from config import ACCOUNT_BALANCE_TWD as _cap
        except Exception:
            _cap = 500000.0
        rows = [t for t in self._counted_pnl_rows(trades) if t.get("closed_at")]
        rows.sort(key=lambda t: str(t.get("closed_at")))
        bal = float(_cap); curve = [{"date": "起始", "balance": round(bal, 0)}]
        peak = bal; max_dd = 0.0; rets = []
        for t in rows:
            pnl = float(t.get("pnl_twd") or 0)
            rets.append(pnl / bal if bal else 0)
            bal += pnl
            curve.append({"date": tpe_date_of(t.get("closed_at")), "balance": round(bal, 0)})
            peak = max(peak, bal)
            if peak > 0:
                max_dd = max(max_dd, (peak - bal) / peak * 100)
        sharpe = None
        if len(rets) >= 10:
            import statistics as _stt
            sd = _stt.pstdev(rets)
            sharpe = round(_stt.mean(rets) / sd, 2) if sd else None
        return curve, round(max_dd, 2), sharpe

    def get_performance_summary(self) -> Dict:
        # ★ 修正：2026-09-16——改成 Postgres 後才發現的新 bug：psycopg2 送 SQL 時會把
        # 整段字串跑一次 Python 的 % 格式化來代入 %s 參數，SQL 內容裡原本寫死的
        # LIKE 'tp%' 這個萬用字元 % 會被誤判成格式化佔位符，因為外面沒有對應的參數
        # 可以代入，就丟出「tuple index out of range」——不是資料庫連線的問題，是
        # 這段 SQL 字串裡的字面 % 跟 psycopg2 的參數代換機制衝突。SQLite 用 ? 佔位符
        # 不會有這個問題，所以之前用 SQLite 從沒踩到。改成把 'tp%' 當成 bound
        # parameter 傳進去（兩種後端都支援, 也更安全），而不是寫死在 SQL 字串裡。
        try:
            # ★ 修正：2026-09-29——使用者回報「實盤紀錄裡有兩筆ETF空單，其中一
            # 檔是債券ETF，空單應該只算研究用途，不該混進實盤勝率」。台股 ETF
            # 代碼慣例一律以「00」開頭（跟 stock_universe._is_etf_code() 用的
            # 同一條規則），放空 ETF——尤其是債券 ETF——在多數券商根本不是一般
            # 散戶帳戶能直接下單的標的（要嘛不能融券、要嘛流動性/借券成本讓
            # 「照訊號價位計算的勝率」跟實際能不能成交脫節），把這類訊號的損益
            # 算進「實盤勝率」會讓這個數字看起來像是真的可執行績效，但其實
            # 混了一部分使用者根本無法照做的訊號。這裡把「ETF + 放空」的已平倉
            # 交易從勝率/損益的加總統計裡剔除（SQL 用 code LIKE '00%' 判斷
            # ETF，跟其餘程式碼同一套慣例），但不刪除資料本身——
            # get_closed_trades() 回傳的明細列表仍然看得到這些交易，只是額外
            # 標成 research_only，讓使用者自己判斷要不要參考，不是憑空消失。
            #
            # ★ 修正：2026-09-29——接上 Postgres 後這段又踩到跟上面同一種
            # % 衝突：etf_short_exclude 字串裡寫死的 code LIKE '00%'，那個
            # % 會被 psycopg2 的參數代換誤判，跟上面 'tp%' 的教訓一模一樣，
            # 只是這次是我自己剛加的程式碼踩進去。同樣改成 bound parameter，
            # 不要把任何字面 % 寫在 SQL 字串裡。
            # 2026-12-09 Codex 第 4 輪 B1：COALESCE 讓方向／代碼為空值的列與 Python 端 research_only 同一判斷（不被 NOT(NULL) 默默排除）
            etf_short_filter = "COALESCE(direction,'')='sell' AND COALESCE(code,'') LIKE ?"  # true＝要排除的 ETF 放空
            with self._conn() as conn:
                row = conn.execute(f"""
                    SELECT COUNT(*) as total,
                           SUM(CASE WHEN result IN ('tp1','tp2','tp3') THEN 1 ELSE 0 END) as wins,
                           SUM(CASE WHEN result='sl' THEN 1 ELSE 0 END) as losses,
                           SUM(CASE WHEN pnl_twd > 0 THEN 1 ELSE 0 END) as net_profitable,
                           SUM(pnl_twd) as total_pnl,
                           AVG(CASE WHEN result LIKE ? THEN pnl_twd ELSE NULL END) as avg_win,
                           AVG(CASE WHEN result='sl' THEN pnl_twd ELSE NULL END) as avg_loss
                    FROM signals WHERE status='closed' AND NOT ({etf_short_filter})
                """, ("tp%", "00%")).fetchone()
                excluded_row = conn.execute(f"""
                    SELECT COUNT(*) as n FROM signals WHERE status='closed' AND {etf_short_filter}
                """, ("00%",)).fetchone()
            total=row["total"] or 0; wins=row["wins"] or 0; losses=row["losses"] or 0
            closed=wins+losses
            net_profitable = row["net_profitable"] or 0        # ★ LIVE05：淨損益>0 的終止交易（含逾期），與「觸及停利」不同
            excluded_etf_shorts = excluded_row["n"] or 0
            # ★ 修正：2026-10-09——原本 "pending": total-closed 會把「已結案但逾期(expired)」
            # 的筆數當成『追蹤中』回傳（total 只數 status='closed'，closed 只數 tp/sl），造成
            # /api/performance 的進行中筆數錯誤。改為分別取真正進行中(status='active')與逾期筆數。
            with self._conn() as c2:
                active_row = c2.execute("SELECT COUNT(*) AS n FROM signals WHERE status='active'").fetchone()
            active_n = int((dict(active_row) if active_row else {}).get("n") or 0)
            expired_n = max(0, total - closed)
            recent = self.get_closed_trades(100)
            for t in recent:
                t["research_only"] = (t.get("direction")=="sell" and str(t.get("code","")).startswith("00"))
            _c100, _dd100, sharpe = self._equity_stats(recent)
            # 曲線與最大回撤用全部已平倉；夏普值維持最近 100 筆（口徑說明不變）。Codex 第 4 輪 B3：全部已平倉讀不到時
            # 不退回最近 100 筆（那樣起點會錯），曲線留空、標成 unavailable，前端顯示「暫時讀不到」。
            curve, max_dd, curve_basis, undated_n, undated_pnl = [], None, "unavailable", None, None
            try:
                _all = self.closed_pnl_rows()
                curve, max_dd, _sh_all = self._equity_stats(_all)
                curve_basis = "all"
                _ud = [r for r in self._counted_pnl_rows(_all) if not r.get("closed_at")]
                undated_n, undated_pnl = len(_ud), round(sum(float(r["pnl_twd"]) for r in _ud), 0)
            except Exception as _e:
                logger.warning(f"get_performance_summary: 全部已平倉讀取失敗，資金曲線暫不顯示：{_e}")
            return {
                "equity_curve_basis": curve_basis,
                # 缺平倉時間的已平倉筆數與損益：計入已實現損益，但無法排進曲線（照實標出，不猜日期）
                "equity_curve_undated": undated_n, "equity_curve_undated_pnl": undated_pnl,
                "equity_curve": curve, "max_drawdown": max_dd, "sharpe": sharpe,
                # ★ 2026-12-06 F-09②：口徑說明（實盤績效的夏普值是逐筆、未年化，與回測頁的年化夏普值不同）
                "sharpe_basis": "逐筆夏普：每筆已平倉損益÷當時帳戶資金的平均÷標準差（最近 100 筆、排除 ETF 放空），"
                                "未年化、未扣除無風險利率；少於 10 筆不計算",
                "total":      total, "closed": closed, "pending": active_n, "expired": expired_n,
                "wins":       wins,  "losses": losses,
                "win_rate":   round(wins/max(closed,1)*100,1),
                # ★ 2026-11-11 LIVE05：績效分母正名（保留上面原欄位對照，不無聲改歷史）。
                #   closed_total＝所有終止交易（含逾期）；decided＝分出勝負(觸停利/停損，排除逾期)；
                #   target_hit_rate＝觸及停利比例(分母 decided)；net_profitable_rate＝淨獲利比例(分母 closed_total)。
                "closed_total":        total,
                "decided":             closed,
                "target_hit":          wins,
                "target_hit_rate":     round(wins/max(closed,1)*100,1),
                "net_profitable":      net_profitable,
                "net_profitable_rate": round(net_profitable/max(total,1)*100,1),
                "total_pnl":  round(row["total_pnl"] or 0,0),
                "avg_win":    round(row["avg_win"]  or 0,0),
                "avg_loss":   round(row["avg_loss"] or 0,0),
                # ★ 修正：2026-09-29——原本是 get_recent_signals(20)（近30天所有
                # 訊號，不分 status），跟上面 total/wins/losses 這幾個只算
                # status='closed' 的統計對不上母體，見 get_closed_trades() 的
                # 說明。改成同樣只抓已平倉交易，兩邊數字才會一致。列表本身仍
                # 包含 ETF 空單（標 research_only=true），只有上面的加總統計
                # 排除它們。
                "recent_trades": recent,
                "excluded_etf_short_count": excluded_etf_shorts,
                # ★ 新增：2026-09-16——三方AI交叉比對後續修正，見 get_slippage_stats()
                # 與 get_winrate_by_weekly_bias() 的定義說明。掛在 /api/performance
                # 既有回應裡，不需要另外開新端點，網站/未來分析都能直接拿到。
                "slippage_stats": self.get_slippage_stats(),
                "winrate_by_weekly_bias": self.get_winrate_by_weekly_bias(),
            }
        except Exception as e:
            self._read_failed()
            logger.error(f"get_performance_summary: {e}")
            return {"db_error": True, "load_failed": True, "equity_curve_basis": "unavailable", "equity_curve": [], "total":0,"wins":0,"losses":0,"win_rate":0,"total_pnl":0,"recent_trades":[],
                     "slippage_stats":{"count":0,"avg_slippage_pct":None},"winrate_by_weekly_bias":{}}

    # ★ 新增：2026-09-16——回應稽核報告 D 部分（回測沒有真正驗證多時框/週線
    # 邏輯）的短期低成本方案：weekly_bias 欄位其實從一開始就已經跟著每筆訊號
    # 存進資料庫（見 save_signal 的 cols 清單），只是從來沒有人真的把它拿出來
    # 跟後續的實際損益做交叉統計——這裡補上這個查詢，讓「週線多頭的訊號勝率
    # 是不是真的比週線中性/空頭高」這個問題，可以直接用實盤累積的資料回答，
    # 不需要動回測引擎、也不需要重建歷史多時框資料集。累積筆數不足時（建議
    # 至少每組20筆以上）不應該拿來做任何參數調整的依據，純觀察用。
    def get_winrate_by_weekly_bias(self) -> Dict:
        try:
            with self._conn() as conn:
                # ★ 修正：2026-10-09——與 get_performance_summary 的勝率定義對齊：分母只算
                # 觸及停損/停利的「決定性」結果（排除 expired），且排除多數券商無法放空的 ETF
                # 空單（code LIKE '00%' 的 sell），避免同一批交易在不同頁面出現不同勝率。
                rows = conn.execute("""
                    SELECT weekly_bias,
                           SUM(CASE WHEN result IN ('tp1','tp2','tp3','sl') THEN 1 ELSE 0 END) as closed,
                           SUM(CASE WHEN result IN ('tp1','tp2','tp3') THEN 1 ELSE 0 END) as wins
                    FROM signals WHERE status='closed' AND weekly_bias IS NOT NULL AND weekly_bias != ''
                          AND NOT (direction='sell' AND code LIKE ?)
                    GROUP BY weekly_bias
                """, ("00%",)).fetchall()
            out = {}
            for r in rows:
                r = dict(r)
                closed = r["closed"] or 0
                wins = r["wins"] or 0
                out[r["weekly_bias"]] = {
                    "closed": closed, "wins": wins,
                    "win_rate": round(wins / max(closed, 1) * 100, 1),
                    "note": "樣本數<20前僅供觀察" if closed < 20 else "",
                }
            return out
        except Exception as e:
            logger.error(f"get_winrate_by_weekly_bias: {e}")
            return {}

    # ── 掃描歷史 ──
    def save_scan_history(self, stats: Dict):
        try:
            with self._conn() as conn:
                _ed = stats.get("errors_detail")
                conn.execute("""
                    INSERT INTO scan_history
                    (scan_date,scanned,signals_found,signals_sent,duration_min,errors,created_at,run_id,errors_detail)
                    VALUES (?,?,?,?,?,?,?,?,?)
                """, (datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d"),stats.get("scanned",0),
                      stats.get("signals_found",0),stats.get("signals_sent",0),
                      stats.get("duration_min",0),stats.get("errors",0),
                      datetime.now(timezone.utc).isoformat(),stats.get("run_id"),
                      json.dumps(_ed, ensure_ascii=False) if _ed else None))
        except Exception as e: logger.error(f"save_scan_history: {e}")

    # ── Meta ──
    def get_meta(self, key: str, default: Any = None) -> Any:
        try:
            with self._conn() as conn:
                row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            v = json.loads(row["value"]) if row else default
            if key in ACCUM_META or key.startswith(ACCUM_PREFIX):
                _mark_unread(key, False)
            return v
        except Exception as e:
            self._read_failed()
            if key in ACCUM_META or key.startswith(ACCUM_PREFIX):
                _mark_unread(key, True)
            logger.warning(f"get_meta({key}): {e}")
            return default

    def read_meta(self, key: str):
        """★ F-07/F-04（2026-11-04）：風控等關鍵資料需要區分「資料不存在」與「資料庫讀取失敗」，
        不能像 get_meta 一樣兩者都回同一個 default。回傳 (status, value)：
        - ("ok", value)   ：讀到且成功解析
        - ("missing", None)：連線正常但該 key 不存在（合法的「尚無資料」）
        - ("error", None) ：資料庫讀取/解析失敗（狀態未知，呼叫端應 fail-closed）"""
        try:
            with self._conn() as conn:
                row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        except Exception as e:
            self._read_failed()          # 2026-12-04：資料庫讀取失敗才記；讓 /api/state 的資料庫健康判斷看得到
            logger.warning(f"read_meta({key}): {e}")
            return ("error", None)
        if row is None:
            return ("missing", None)
        try:
            return ("ok", json.loads(row["value"]))
        except Exception as e:           # 單一值內容壞掉：這個 key 讀不到，但不代表資料庫故障
            logger.warning(f"read_meta({key}) 解析失敗: {e}")
            return ("error", None)

    def list_meta_prefix(self, prefix: str):
        """列出 key 以 prefix 開頭的 meta。回傳 ("ok", {key: value}) 或 ("error", {})（讀取失敗，呼叫端不可當成沒有資料）。
        LIKE 的 _ 是萬用字元，所以取回後再用 startswith 過濾一次。單筆內容壞掉就略過該筆。"""
        if not prefix:
            return ("error", {})
        try:
            with self._conn() as conn:
                rows = conn.execute("SELECT key, value FROM meta WHERE key LIKE ?", (prefix + "%",)).fetchall()
        except Exception as e:
            self._read_failed()
            logger.warning(f"list_meta_prefix({prefix}): {e}")
            return ("error", {})
        out = {}
        for r in rows:
            k = r["key"]
            if not str(k).startswith(prefix):
                continue
            try:
                out[k] = json.loads(r["value"])
            except Exception as e:
                logger.warning(f"list_meta_prefix({k}) 解析失敗: {e}")
        return ("ok", out)

    def delete_meta(self, key: str) -> bool:
        try:
            with self._conn() as conn:
                conn.execute("DELETE FROM meta WHERE key=?", (key,))
            return True
        except Exception as e:
            logger.warning(f"delete_meta({key}): {e}")
            return False

    def prune_meta_prefix(self, prefix: str, older_than_days: int) -> int:
        """刪除 key 以 prefix 開頭、且 updated_at 早於 N 天前的 meta 列，回傳刪除筆數。
        2026-11-14 記憶體／磁碟稽核：finmind_data 的持久快取鍵（fm:<雜湊>）含查詢起日，短 TTL 的鍵
        每天換新、長 TTL 的鍵每月換新——超過一個多月沒更新的鍵之後不可能再被讀到。"""
        if not prefix or older_than_days < 7:
            return 0          # 防呆：不允許空前綴或過短期限
        cut = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat()
        try:
            with self._conn() as conn:
                like = prefix.replace("!", "!!").replace("_", "!_").replace("%", "!%") + "%"      # _ 與 % 在 LIKE 是萬用字元
                cur = conn.execute("DELETE FROM meta WHERE key LIKE ? ESCAPE '!' AND updated_at < ?", (like, cut))
                return int(getattr(cur, "rowcount", 0) or 0)
        except Exception as e:
            logger.warning(f"prune_meta_prefix({prefix}): {e}")
            return 0

    # 2026-11-17 資料庫 1GB 爆滿停機：ohlcv_bars 占 761MB／830MB，主因小時 K 只進不出。
    # 只允許清理白名單內的週期；日線、週線不清（影子追蹤與回放要讀完整日線）。
    _OHLCV_PRUNABLE = {"hourly": 120}     # 週期 → 最短保留天數（防呆下限）

    def prune_ohlcv_bars(self, tf_key: str, older_than_days: int) -> int:
        """刪除指定週期、bar_date 早於 N 天前的 K 棒，回傳刪除筆數。只接受白名單週期且不得短於下限。"""
        floor = self._OHLCV_PRUNABLE.get(tf_key)
        if floor is None or older_than_days < floor:
            return 0
        cut = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).date().isoformat()
        try:
            with self._conn() as conn:
                cur = conn.execute("DELETE FROM ohlcv_bars WHERE tf_key=? AND bar_date < ?", (tf_key, cut))
                return int(getattr(cur, "rowcount", 0) or 0)
        except Exception as e:
            logger.warning(f"prune_ohlcv_bars({tf_key}): {e}")
            return 0

    def db_size_bytes(self) -> Optional[int]:
        """Postgres 資料庫大小（bytes）；SQLite 回傳檔案大小；取不到回傳 None。"""
        try:
            if USE_PG:
                with self._conn() as conn:
                    return int(conn.execute("SELECT pg_database_size(current_database()) AS b").fetchone()["b"])
            import os as _os
            return _os.path.getsize(DB_PATH)
        except Exception as e:
            logger.warning(f"db_size_bytes: {e}")
            return None

    def ops_db_stats(self) -> Dict:
        """2026-12-04 維運中心：資料庫往返時間、容量、目前連線數。只讀；連不上時拋例外（呼叫端標「讀不到」）。
        容量／連線數取不到時為 None（不猜）。"""
        import time as _t
        t0 = _t.perf_counter()
        size = conns = None
        with self._conn() as conn:
            conn.execute("SELECT 1").fetchone()
            ping = round((_t.perf_counter() - t0) * 1000)
            if USE_PG:
                try:
                    size = int(conn.execute("SELECT pg_database_size(current_database()) AS b").fetchone()["b"])
                    conns = int(conn.execute("SELECT COUNT(*) AS n FROM pg_stat_activity "
                                             "WHERE datname = current_database()").fetchone()["n"])
                except Exception as e:
                    logger.warning(f"ops_db_stats: {e}")
        if not USE_PG:
            try:
                import os as _os
                size = _os.path.getsize(DB_PATH)
            except Exception:
                size = None
        return {"backend": "postgres" if USE_PG else "sqlite", "ping_ms": ping, "size_bytes": size, "connections": conns}

    def set_meta(self, key: str, value: Any) -> bool:
        """寫入 meta。★ F-07（2026-11-04）：改為回傳是否成功，讓關鍵資料（如每日虧損）
        的呼叫端能得知寫入失敗、不把失敗當成功；既有忽略回傳值的呼叫端行為不變。"""
        if _is_unread(key):                    # 1/1：上一次讀這份累積紀錄失敗，手上是空的：不寫，等下一次讀成功
            logger.warning(f"set_meta({key})：上次讀取失敗，這次不寫，避免空資料蓋掉舊紀錄")
            return False
        try:
            if USE_PG:
                sql = ("INSERT INTO meta(key,value,updated_at) VALUES(?,?,?) "
                       "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at")
            else:
                sql = "INSERT OR REPLACE INTO meta(key,value,updated_at) VALUES(?,?,?)"
            with self._conn() as conn:
                conn.execute(sql,
                    (key, json.dumps(value,ensure_ascii=False), datetime.now(timezone.utc).isoformat())
                )
            return True
        except Exception as e:
            logger.error(f"set_meta: {e}")
            return False

    def set_meta_many(self, items: dict) -> bool:
        """在同一筆交易內寫入多個 meta（全部成功或全部不寫），回傳是否成功。
        2026-12-20 外部審查 B01：背景回測的「完整結果」與「完成狀態」必須一起寫入，
        不可出現進度寫成完成、結果卻還是上一輪的情形。"""
        if not items:
            return True
        try:
            if USE_PG:
                sql = ("INSERT INTO meta(key,value,updated_at) VALUES(?,?,?) "
                       "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at")
            else:
                sql = "INSERT OR REPLACE INTO meta(key,value,updated_at) VALUES(?,?,?)"
            now = datetime.now(timezone.utc).isoformat()
            rows = [(k, json.dumps(v, ensure_ascii=False), now) for k, v in items.items()]   # 先序列化：失敗就一筆都不寫
            with self._conn() as conn:
                for r in rows:
                    conn.execute(sql, r)
            return True
        except Exception as e:
            logger.error(f"set_meta_many({','.join(items)}): {e}")
            return False

    # ── 學習模型（影子）版本切換：2026-12-20 審查 M06 ──
    _LM_TXN_LOCK = 7272026122001          # Postgres advisory lock 編號（只給學習模型版本切換用）

    def write_metas_atomic(self, items: dict, expect: dict = None) -> str:
        """同一筆交易寫入多個 meta 鍵（學習模型權重＋中繼資料一起切換，讀者只看得到完整舊版或完整新版）。
        expect：{鍵: 期望的現值}（None＝必須不存在），在同一交易內先上鎖再比對，不符回 "conflict"、不寫入。
        回傳 "ok"／"conflict"／"error"（失敗時整筆回滾）。"""
        try:
            payload = [(k, json.dumps(v, ensure_ascii=False)) for k, v in items.items()]
        except Exception as e:
            logger.error(f"write_metas_atomic 序列化: {e}")
            return "error"
        now = datetime.now(timezone.utc).isoformat()
        if USE_PG:
            sql = ("INSERT INTO meta(key,value,updated_at) VALUES(?,?,?) "
                   "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at")
        else:
            sql = "INSERT OR REPLACE INTO meta(key,value,updated_at) VALUES(?,?,?)"
        try:
            with self._conn() as conn:
                if USE_PG:
                    conn.execute("SELECT pg_advisory_xact_lock(?)", (self._LM_TXN_LOCK,))
                else:
                    conn.execute("BEGIN IMMEDIATE")
                for k, want in (expect or {}).items():
                    row = conn.execute("SELECT value FROM meta WHERE key=?", (k,)).fetchone()
                    cur = json.loads(row["value"]) if row else None
                    if cur != want:
                        return "conflict"
                for k, s in payload:
                    conn.execute(sql, (k, s, now))
            return "ok"
        except Exception as e:
            logger.error(f"write_metas_atomic: {e}")
            return "error"

    def read_metas(self, keys):
        """一句 SELECT 讀多個 meta 鍵（同一快照）。回 ("ok", {鍵: 值})（不存在的鍵不列）或 ("error", {})。"""
        keys = list(keys)
        if not keys:
            return ("ok", {})
        try:
            with self._conn() as conn:
                rows = conn.execute("SELECT key, value FROM meta WHERE key IN (" + ",".join("?" * len(keys)) + ")",
                                    tuple(keys)).fetchall()
        except Exception as e:
            self._read_failed()
            logger.warning(f"read_metas: {e}")
            return ("error", {})
        try:
            return ("ok", {r["key"]: json.loads(r["value"]) for r in rows})
        except Exception as e:
            logger.warning(f"read_metas 解析失敗: {e}")
            return ("error", {})

    def set_meta_if_absent(self, key: str, value: Any) -> bool:
        """只在 key 不存在時寫入（兩個實例同時初始化時以先寫入者為準）。回傳是否執行成功（不代表是本次寫入的）。"""
        try:
            if USE_PG:
                sql = "INSERT INTO meta(key,value,updated_at) VALUES(?,?,?) ON CONFLICT (key) DO NOTHING"
            else:
                sql = "INSERT OR IGNORE INTO meta(key,value,updated_at) VALUES(?,?,?)"
            with self._conn() as conn:
                conn.execute(sql, (key, json.dumps(value, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
            return True
        except Exception as e:
            logger.error(f"set_meta_if_absent: {e}")
            return False

    def set_meta_if_newer(self, key: str, value: Any, stamp: float) -> bool:
        """12/06：條件式寫入 meta——只有 stamp（epoch 秒）比資料庫裡那筆新才寫，比較與寫入在同一個 SQL 完成
        （多實例並行時不讓較舊的快照覆蓋較新的）。updated_at 存成固定寬度的 UTC 時間字串，可直接比大小。
        回傳是否真的寫入；資料庫錯誤回 False。"""
        ts = datetime.fromtimestamp(float(stamp), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")
        sql = ("INSERT INTO meta(key,value,updated_at) VALUES(?,?,?) "
               "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at "
               "WHERE meta.updated_at IS NULL OR EXCLUDED.updated_at > meta.updated_at")
        try:
            with self._conn() as conn:
                cur = conn.execute(sql, (key, json.dumps(value, ensure_ascii=False), ts))
                return (cur.rowcount or 0) > 0
        except Exception as e:
            logger.warning(f"set_meta_if_newer({key}): {e}")
            return False

    def insert_meta_if_absent(self, key: str, value: Any):
        """只在鍵不存在時寫入 meta（同一個 SQL 判斷，多台並行時不覆蓋已存在的列）。
        回傳 True＝這次寫入、False＝已存在（沒有覆蓋）、None＝資料庫錯誤（P0 租約 Codex 第 9 輪 M3）。"""
        try:
            sql = ("INSERT INTO meta(key,value,updated_at) VALUES(?,?,?) ON CONFLICT (key) DO NOTHING" if USE_PG
                   else "INSERT OR IGNORE INTO meta(key,value,updated_at) VALUES(?,?,?)")
            with self._conn() as conn:
                cur = conn.execute(sql, (key, json.dumps(value, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
                return (cur.rowcount or 0) > 0
        except Exception as e:
            logger.error(f"insert_meta_if_absent: {e}")
            return None

    def update_meta_existing(self, key: str, value: Any) -> bool:
        """只更新已存在的 meta（不存在就不寫）：回傳是否真的更新到一列。
        用在「另一台可能剛刪掉」的鍵，避免 set_meta 的 upsert 把已刪除的資料插回去（Codex 12/05 第6輪）。"""
        try:
            with self._conn() as conn:
                cur = conn.execute("UPDATE meta SET value=?, updated_at=? WHERE key=?",
                                   (json.dumps(value, ensure_ascii=False), datetime.now(timezone.utc).isoformat(), key))
                return (cur.rowcount or 0) > 0
        except Exception as e:
            logger.error(f"update_meta_existing: {e}")
            return False

    # ── 連虧計數 ──
    def get_consec_loss(self, symbol: str) -> int:
        return self.get_meta(f"consec_loss_{symbol}", 0)

    def set_consec_loss(self, symbol: str, count: int):
        self.set_meta(f"consec_loss_{symbol}", count)

    # ── 資金曲線 ──
    def append_equity(self, balance: float):
        curve = self.get_meta("equity_curve", [])
        curve.append({"ts": datetime.now(timezone.utc).isoformat(), "balance": balance})
        if len(curve) > 500: curve = curve[-500:]
        self.set_meta("equity_curve", curve)

    def get_equity_curve(self) -> List[Dict]:
        return self.get_meta("equity_curve", [])

    # ── K線持久化快取 ──
    # ★ 新增：2026-09-24——回應使用者要求：fetch_ohlcv() 先前每次呼叫都對
    # yfinance 重新下載整段歷史（daily 一年、weekly 五年、hourly 90天），
    # 這是先前稽核就記錄過的「單次全市場掃描要7分鐘」最大瓶頸——只有進程內的
    # 記憶體 TTL 快取（見 data_fetcher._cache），每次 Render 重新部署/重啟
    # process 就整個歸零，隔天又要重新全部下載一次。改成把K棒存進這裡（跟
    # signals 用同一個 Postgres，真正持久化、不隨部署清空），之後只需要對
    # yfinance 要「上次快取日期之後」的新增K棒（通常1~2根），大幅縮短每檔
    # 股票的等待時間，也降低對外部 API 的請求量/被限流風險。
    def get_ohlcv_last_date(self, ticker: str, tf_key: str) -> Optional[str]:
        try:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT MAX(bar_date) as d FROM ohlcv_bars WHERE ticker=? AND tf_key=?",
                    (ticker, tf_key)
                ).fetchone()
            return row["d"] if row and row["d"] else None
        except Exception as e:
            logger.warning(f"get_ohlcv_last_date {ticker}/{tf_key}: {e}")
            return None

    # ── 官方成交量（張）：Yahoo 的成交量與證交所／櫃買官方數字常差 5～15%，K 線改以官方為準 ──
    _ov_ready = False

    def _ensure_ov(self):
        if self._ov_ready:
            return
        try:
            with self._conn() as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS official_volume (code TEXT, bar_date TEXT, lots BIGINT, updated_at TEXT, PRIMARY KEY (code, bar_date))")
            self._ov_ready = True
        except Exception as e:
            logger.warning(f"_ensure_ov: {e}")

    ov_rev: Dict[str, int] = {}           # 日期 → 官方成交量寫入次數（12/27）：讀的人用它判斷自己的快取是不是舊的

    def upsert_official_volumes(self, rows) -> bool:
        """rows: [(code, 'YYYY-MM-DD', lots)]。寫入成功回 True，失敗回 False（只記 log）。"""
        if not rows:
            return True
        self._ensure_ov()
        try:
            # 12/28：正式環境逐列寫 1,300 多列時碰過資料庫逾時。改成一次寫一批，且固定照（日期、代號）排序：
            # 收盤定案與補檔同時寫同一天時，兩邊鎖列的順序一致，不會互相卡住。同一批裡重複的列以最後一筆為準
            now = datetime.now(timezone.utc).isoformat()
            vals = [(c, d, l, now) for (d, c), l in sorted({(d, c): int(l) for c, d, l in rows}.items())]
            with self._conn() as conn:
                for i in range(0, len(vals), 200):
                    part = vals[i:i + 200]
                    conn.execute(f"INSERT INTO official_volume(code,bar_date,lots,updated_at) VALUES {','.join(['(?,?,?,?)'] * len(part))} "
                                 "ON CONFLICT (code,bar_date) DO UPDATE SET lots=EXCLUDED.lots,updated_at=EXCLUDED.updated_at",
                                 tuple(x for r in part for x in r))
            for d in {r[1] for r in rows}:
                self.ov_rev[d] = self.ov_rev.get(d, 0) + 1
            return True
        except Exception as e:
            logger.warning(f"upsert_official_volumes: {e}")
            return False

    _notice_ready = False

    def prune_notice_log(self, max_age_days: int = 40) -> int:
        """2026-12-06 系統檢查：notice_log 只在同一個 key 再被認領時才刪舊列，帶日期或內容雜湊的 key 永遠不會再出現，
        表會無限成長。最長的去重期間是 30 天（alert:unresolvable），這裡清掉 40 天以前的列。回傳刪除筆數。"""
        import time as _t
        try:
            with self._conn() as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS notice_log (k TEXT PRIMARY KEY, ts BIGINT)")
                cur = conn.execute("DELETE FROM notice_log WHERE ts<?", (int(_t.time()) - max_age_days * 86400,))
                n = int(cur.rowcount or 0)
            try:                                  # 嚴格閘門的附屬列一起清（表可能還沒建立）
                self._ensure_gate()
                with self._conn() as conn:
                    conn.execute("DELETE FROM notice_gate WHERE ts<?", (int(_t.time()) - max_age_days * 86400,))
            except Exception as e:
                logger.warning(f"prune notice_gate: {e}")
            return n
        except Exception as e:
            logger.warning(f"prune_notice_log: {e}")
            return 0

    def claim_notice(self, key: str, ttl_sec: int = 600) -> bool:
        with _critical():                    # F-02：維持原本行為（見 _critical）
            return self._claim_notice_impl(key, ttl_sec)

    def _claim_notice_impl(self, key: str, ttl_sec: int = 600) -> bool:
        """跨實例去重：ttl_sec 秒內同一個 key 只有第一個呼叫者回傳 True（可以發送）。
        部署時 Render 會讓新舊實例短暫並存，排程各觸發一次，靠共用資料庫擋掉重複推播。
        資料庫出錯時採「放行」（寧可偶爾重複，也不能漏發）。"""
        import time as _t
        try:
            if not self._notice_ready:
                with self._conn() as conn:
                    conn.execute("CREATE TABLE IF NOT EXISTS notice_log (k TEXT PRIMARY KEY, ts BIGINT)")
                self._notice_ready = True
            now = int(_t.time())
            with self._conn() as conn:
                conn.execute("DELETE FROM notice_log WHERE k=? AND ts<?", (key, now - ttl_sec))
                if USE_PG:
                    cur = conn.execute("INSERT INTO notice_log(k,ts) VALUES(?,?) ON CONFLICT (k) DO NOTHING", (key, now))
                else:
                    cur = conn.execute("INSERT OR IGNORE INTO notice_log(k,ts) VALUES(?,?)", (key, now))
                return (cur.rowcount or 0) > 0
        except Exception as e:
            logger.warning(f"claim_notice: {e}")
            return True

    # ───────── 跨實例執行權（lease）─────────
    # ★ 2026-12-02 Codex 審查 [01]：Render 零停機部署時新舊兩台會同時跑排程，掃描與 08:20 正式定案可能各跑一次
    # （各自占用風險額度、重複推播）。程序內的鎖管不到另一台，改以共用資料庫的「租約」決定誰執行：
    # 取得者每 60 秒續約；程序被砍掉時租約最多 ttl 秒後自動失效，讓看門狗／補跑可以接手。
    _lease_ready = False

    def _ensure_lease(self):
        if not self._lease_ready:
            with self._conn() as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS run_lease (k TEXT PRIMARY KEY, holder TEXT, "
                             "expires BIGINT, acquired BIGINT)")
            self._lease_ready = True

    def acquire_lease_status(self, key: str, holder: str, ttl_sec: int = 180) -> str:
        with _critical():                    # F-02：維持原本行為（見 _critical）
            return self._acquire_lease_impl(key, holder, ttl_sec)

    @staticmethod
    def _extend_lease(conn, key: str, holder: str, asked: int, ttl_sec: int) -> None:
        """等鎖等了一陣子才取得：到期時間從現在算起（同一筆交易、這一列還鎖著），不然回報取得時可能已經過期。"""
        import time as _t
        now = int(_t.time())
        if now > asked:
            conn.execute("UPDATE run_lease SET expires=? WHERE k=? AND holder=?", (now + ttl_sec, key, holder))

    def _acquire_lease_impl(self, key: str, holder: str, ttl_sec: int = 180) -> str:
        """取得租約。回傳 "ok"（取得）、"held"（另一個持有者的租約未逾期）、"error"（資料庫出錯，狀態未知）。
        ★ 2026-12-06 F-05／SYS-03（站主核准）：原本資料庫出錯時「放行」，部署重疊又遇資料庫故障時兩台可能各跑一次、
        各寫一筆正式訊號。改為回報 error，由呼叫端重試後仍失敗就拒絕執行（fail-closed）。"""
        import time as _t
        try:
            self._ensure_lease()
            now = int(_t.time())
            with self._conn() as conn:
                conn.execute("INSERT INTO run_lease(k,holder,expires,acquired) VALUES(?,?,?,?) "
                             "ON CONFLICT (k) DO UPDATE SET holder=excluded.holder, expires=excluded.expires, "
                             "acquired=excluded.acquired WHERE run_lease.expires < ?",
                             (key, holder, now + ttl_sec, now, now))
                row = conn.execute("SELECT holder FROM run_lease WHERE k=?", (key,)).fetchone()
                mine = bool(row) and row["holder"] == holder
                if mine:
                    self._extend_lease(conn, key, holder, now, ttl_sec)
            return "ok" if mine else "held"
        except Exception as e:
            logger.warning(f"acquire_lease({key}): {e}")
            return "error"

    def acquire_lease(self, key: str, holder: str, ttl_sec: int = 180) -> bool:
        """取得租約，回傳是否取得。資料庫出錯時回 False（fail-closed，F-05）。"""
        return self.acquire_lease_status(key, holder, ttl_sec) == "ok"

    def renew_lease_status(self, key: str, holder: str, ttl_sec: int = 180) -> str:
        with _critical():                    # F-02：維持原本行為（見 _critical）
            return self._renew_lease_impl(key, holder, ttl_sec)

    def _renew_lease_impl(self, key: str, holder: str, ttl_sec: int = 180) -> str:
        """續約。回傳 "ok"（仍持有）、"lost"（已不是持有者，或自己的租約已逾期）、"error"（資料庫出錯，狀態未知）。
        F-05：租約已逾期（expires < now）就不再續回來——逾期期間另一台可能已判定可接手，續回來會讓兩台都以為自己持有。"""
        import time as _t
        try:
            self._ensure_lease()
            now = int(_t.time())
            with self._conn() as conn:
                cur = conn.execute("UPDATE run_lease SET expires=? WHERE k=? AND holder=? AND expires>=?",
                                   (now + ttl_sec, key, holder, now))
                mine = (cur.rowcount or 0) > 0
                if mine:
                    self._extend_lease(conn, key, holder, now, ttl_sec)
                return "ok" if mine else "lost"
        except Exception as e:
            logger.warning(f"renew_lease({key}): {e}")
            return "error"

    def renew_lease(self, key: str, holder: str, ttl_sec: int = 180) -> bool:
        """續約；回傳是否仍是持有者。資料庫出錯時回 True（相容舊呼叫端；scanner._RunLease 改用 renew_lease_status，
        出錯超過 TTL 就視為失去執行權）。"""
        return self.renew_lease_status(key, holder, ttl_sec) != "lost"

    def release_lease(self, key: str, holder: str) -> None:
        with _critical():                    # F-02：維持原本行為（見 _critical）
            self._release_lease_impl(key, holder)

    def _release_lease_impl(self, key: str, holder: str) -> None:
        try:
            self._ensure_lease()
            with self._conn() as conn:
                conn.execute("DELETE FROM run_lease WHERE k=? AND holder=?", (key, holder))
        except Exception as e:
            logger.warning(f"release_lease({key}): {e}")

    def lease_info(self, key: str):
        try:
            self._ensure_lease()
            with self._conn() as conn:
                row = conn.execute("SELECT holder, expires, acquired FROM run_lease WHERE k=?", (key,)).fetchone()
            return dict(row) if row else None
        except Exception:
            return None

    def lease_active(self, key: str) -> Optional[bool]:
        """這把租約目前是否有人持有且未逾期；資料庫讀不到回 None（狀態未知）。
        SYS-02：看門狗／補跑據此判斷「另一台正在跑」，不扣自動重試次數。"""
        import time as _t
        try:
            self._ensure_lease()
            with self._conn() as conn:
                row = conn.execute("SELECT expires FROM run_lease WHERE k=?", (key,)).fetchone()
            return bool(row) and int(row["expires"] or 0) >= int(_t.time())
        except Exception as e:
            logger.warning(f"lease_active({key}): {e}")
            return None

    def read_meta_with_ts(self, key: str):
        """回傳 (status, value, updated_at)；status 同 read_meta。SYS-02 孤兒清理用（條件更新比對 updated_at）。"""
        try:
            with self._conn() as conn:
                row = conn.execute("SELECT value, updated_at FROM meta WHERE key=?", (key,)).fetchone()
        except Exception as e:
            logger.warning(f"read_meta_with_ts({key}): {e}")
            return ("error", None, None)
        if row is None:
            return ("missing", None, None)
        try:
            return ("ok", json.loads(row["value"]), row["updated_at"])
        except Exception:
            return ("error", None, None)

    def update_meta_if_unchanged(self, key: str, value: Any, updated_at: str) -> bool:
        """只在這一列的 updated_at 仍是讀到時的值才更新（期間被別人寫過就不覆蓋），回傳是否更新到。"""
        try:
            with self._conn() as conn:
                cur = conn.execute("UPDATE meta SET value=?, updated_at=? WHERE key=? AND updated_at=?",
                                   (json.dumps(value, ensure_ascii=False), datetime.now(timezone.utc).isoformat(),
                                    key, updated_at))
                return (cur.rowcount or 0) > 0
        except Exception as e:
            logger.warning(f"update_meta_if_unchanged({key}): {e}")
            return False

    def notice_age(self, key: str):
        """這個 key 幾秒前登記過；沒有登記、或讀不到回 None。只讀，不登記。"""
        import time as _t
        try:
            if not self._notice_ready:
                return None
            with self._conn() as conn:
                r = conn.execute("SELECT ts FROM notice_log WHERE k=?", (key,)).fetchone()
            return None if r is None else max(0, int(_t.time()) - int(r[0]))
        except Exception as e:
            logger.warning(f"notice_age: {type(e).__name__}")
            return None

    def release_notice(self, key: str) -> None:
        with _critical():                    # F-02：維持原本行為（見 _critical）
            self._release_notice_impl(key)

    def _release_notice_impl(self, key: str) -> None:
        """撤銷 claim_notice 的登記（發送失敗時呼叫），讓之後的重送不會被誤判為「已送過」。"""
        try:
            with self._conn() as conn:
                conn.execute("DELETE FROM notice_log WHERE k=?", (key,))
        except Exception as e:
            logger.warning(f"release_notice: {e}")

    # ───────── 嚴格閘門（站主盤前／盤後報告；W10b TS-003 第 1 步，站主核准 OD-1206-01 (a)）─────────
    # claim_notice 在資料庫錯誤時放行、release_notice 不比對持有者：滾動部署時舊實例出錯放行、新實例恢復後再登記，
    # 同一份報告會送兩次。嚴格閘門與 claim_notice 共用 notice_log 的同一個業務鍵（舊版已登記的也擋得住，反之亦然），
    # 另在同一交易內寫 notice_gate：持有者、路徑（legacy／ledger）、版本、傳輸狀態（not_started／started／done）。
    # notice_log 有列但 notice_gate 沒有＝舊版 claim_notice 登記的，視為「舊路徑已處理」。
    # 部署交接期（12/06 複審 #2）：新版在資料庫錯誤時一律不送，所以「新版放行＋舊版放行」不會發生；
    # 仍可能雙發的只剩舊版自己的放行——舊版實例的 claim_notice 遇到資料庫錯誤時回 True 照送，這時新版若已取得
    # （或之後取得）閘門也會送。這是舊程式碼的行為，新版無法阻止；第 1 步上線完成（所有實例都換新版）後就不再存在。
    # ★ 部署程序（12/06 二審 #7；三審 #5 依實際排程更正時段）：第 1 步與第 2 步的部署（含任何新舊實例並存的
    #   滾動部署、重啟）在交易日必須避開兩個報告推播窗（台北時間）：
    #     · 盤前 08:30–13:30：排程 08:35（misfire 寬限到 09:05）、AI 重試約 +8／+16 分鐘，
    #       重啟補發（job_report_boot_catchup）在 08:35 之後、推播期限 13:30 之前都會補產生並推播；
    #     · 盤後 21:30–24:00：排程 21:35（寬限到 22:05）、AI 重試約 +20／+40 分鐘，重啟補發 21:35 之後到當日 24:00。
    #   （帳本開啟時 job_report_delivery_retry 在 08–13 時與 21–23 時每 10 分鐘補送，00 時那一輪只記過期事件、不送。）
    #   休市日（週末、國定假日）不產生也不推播報告。部署前確認當天已過的報告閘門是 done，部署後看一次站主頁「報告未完成段落」。
    _gate_ready = False

    # ── AI 用量事件（2026-12-20 工程審查 D05）──
    # 原本 AI 用量整份存在 meta「llm_usage」，每次記帳讀-改-寫；鎖只在程序內，部署時新舊實例重疊會互相覆蓋（少算）。
    # 改為每次 LLM 呼叫寫一筆唯一事件（event_id 主鍵，重送 ON CONFLICT DO NOTHING 不重複計），每日總量用 SUM 取得。
    # 權杖數或成本拿不到就存 NULL（未知），不補 0。舊的 meta 鍵保留唯讀，作為改版前的歷史（llm.py 合併顯示）。
    _llm_usage_ready = False
    _llm_usage_try_at = 0.0
    LLM_USAGE_DDL = ("CREATE TABLE IF NOT EXISTS llm_usage_events ("
                     "event_id TEXT PRIMARY KEY, occurred_at TEXT NOT NULL, tpe_day TEXT NOT NULL, "
                     "provider TEXT NOT NULL, model TEXT, usage_source TEXT NOT NULL, usage_status TEXT NOT NULL, "
                     "in_tokens BIGINT, out_tokens BIGINT, cost_usd DOUBLE PRECISION, origin TEXT, recorded_at TEXT)")
    LLM_USAGE_INDEX = "CREATE INDEX IF NOT EXISTS idx_llm_usage_day ON llm_usage_events(tpe_day, provider)"

    def _ensure_llm_usage_events(self):
        import time as _t
        self._llm_usage_try_at = _t.time()
        with self._conn() as conn:
            conn.execute(self.LLM_USAGE_DDL)
            conn.execute(self.LLM_USAGE_INDEX)
        self._llm_usage_ready = True

    def _llm_usage_table_ok(self) -> bool:
        """表已確認存在回 True。啟動建表失敗時，使用時補建一次（距上次嘗試 10 分鐘以上才再試），平常不跑 DDL。"""
        import time as _t
        if self._llm_usage_ready:
            return True
        if _t.time() - self._llm_usage_try_at < 600:
            return False
        try:
            self._ensure_llm_usage_events()
        except Exception as e:
            logger.warning(f"llm_usage_events 補建失敗：{e}")
        return self._llm_usage_ready

    def insert_llm_usage_events(self, events) -> bool:
        """在同一筆交易內寫入多筆 AI 用量事件；同一個 event_id 重送不重複（ON CONFLICT DO NOTHING）。
        回傳 True＝這些事件都已在資料庫裡（新寫入或早已存在）；False＝寫入失敗，呼叫端保留待補、下次重送。"""
        events = list(events or [])
        if not events:
            return True
        if not self._llm_usage_table_ok():
            return False
        sql = ("INSERT INTO llm_usage_events(event_id,occurred_at,tpe_day,provider,model,usage_source,usage_status,"
               "in_tokens,out_tokens,cost_usd,origin,recorded_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
               "ON CONFLICT (event_id) DO NOTHING")
        now = datetime.now(timezone.utc).isoformat()
        try:
            with self._conn() as conn:
                for ev in events:
                    conn.execute(sql, (ev["event_id"], ev["occurred_at"], ev["tpe_day"], ev["provider"], ev.get("model"),
                                       ev["usage_source"], ev["usage_status"], ev.get("in_tokens"), ev.get("out_tokens"),
                                       ev.get("cost_usd"), ev.get("origin"), now))
            return True
        except Exception as e:
            logger.warning(f"insert_llm_usage_events: {e}")
            return False

    def read_llm_usage_summary(self):
        """AI 用量事件依（台北日期, 供應商）加總，另附最近一筆。回傳 ("ok", {"daily": [...], "last": {...}|None, "events": n})
        或 ("error", None)（讀不到：呼叫端應顯示未知，不可當成 0）。"""
        if not self._llm_usage_table_ok():
            return ("error", None)
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT tpe_day, provider, COUNT(*) AS calls, SUM(in_tokens) AS tin, SUM(out_tokens) AS tout, "
                    "SUM(CASE WHEN in_tokens IS NULL OR out_tokens IS NULL THEN 1 ELSE 0 END) AS tok_unknown, "
                    "SUM(CASE WHEN usage_status <> 'confirmed' THEN 1 ELSE 0 END) AS unconfirmed, "
                    "SUM(cost_usd) AS cost, SUM(CASE WHEN cost_usd IS NULL THEN 1 ELSE 0 END) AS cost_unknown "
                    "FROM llm_usage_events GROUP BY tpe_day, provider").fetchall()
                last = conn.execute(
                    "SELECT occurred_at, provider, model, in_tokens, out_tokens, usage_source, usage_status "
                    "FROM llm_usage_events ORDER BY occurred_at DESC, event_id DESC LIMIT 1").fetchone()
        except Exception as e:
            self._read_failed()
            logger.warning(f"read_llm_usage_summary: {e}")
            return ("error", None)

        def _i(v):
            return None if v is None else int(v)
        daily = [{"day": r["tpe_day"], "provider": r["provider"], "calls": int(r["calls"] or 0),
                  "in": _i(r["tin"]), "out": _i(r["tout"]), "tokens_unknown": int(r["tok_unknown"] or 0),
                  "unconfirmed": int(r["unconfirmed"] or 0),
                  "cost_usd": None if r["cost"] is None else float(r["cost"]), "cost_unknown": int(r["cost_unknown"] or 0)}
                 for r in rows]
        lst = None
        if last:
            lst = {"at": last["occurred_at"], "provider": last["provider"], "model": last["model"],
                   "in": _i(last["in_tokens"]), "out": _i(last["out_tokens"]),
                   "usage_source": last["usage_source"], "usage_status": last["usage_status"]}
        return ("ok", {"daily": daily, "last": lst, "events": sum(d["calls"] for d in daily)})

    def _ensure_gate(self):
        if not self._gate_ready:
            with self._conn() as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS notice_log (k TEXT PRIMARY KEY, ts BIGINT)")
                conn.execute("CREATE TABLE IF NOT EXISTS notice_gate (k TEXT PRIMARY KEY, holder TEXT, path TEXT, "
                             "version TEXT, transmit TEXT, ts BIGINT, updated_at BIGINT)")
            self._gate_ready = True

    def claim_gate(self, key: str, ttl_sec: int, holder: str, path: str, version: Optional[str] = None,
                   transmit: str = "not_started", extra=None) -> str:
        """回傳 "ok"（取得）／"taken"（別人已登記，含舊版 claim_notice）／"error"（資料庫錯誤：不放行）。
        12/06 複審 #1：transmit 可直接給 "started"，extra(conn) 在同一個交易內執行（例如寫入全部投遞段落）——
        取得發送權、標記已開始傳輸與登記段落是同一個交易，不會停在「已取得、還沒標記」的中間狀態；
        extra 失敗時整個交易回滾（等同沒取得），回 "error"。
        12/06 二審 #2：notice_log 已有列、但 notice_gate 的持有者就是這次的 holder（同一次推播的重試）→ 冪等重取，回 "ok"。"""
        import time as _t
        try:
            self._ensure_gate()
            now = int(_t.time())
            with self._conn() as conn:
                conn.execute("DELETE FROM notice_log WHERE k=? AND ts<?", (key, now - ttl_sec))
                if USE_PG:
                    cur = conn.execute("INSERT INTO notice_log(k,ts) VALUES(?,?) ON CONFLICT (k) DO NOTHING", (key, now))
                else:
                    cur = conn.execute("INSERT OR IGNORE INTO notice_log(k,ts) VALUES(?,?)", (key, now))
                if (cur.rowcount or 0) <= 0:
                    # 12/06 二審 #2：Postgres 提交成功但用戶端收到例外（提交結果不明）時，呼叫端會用同一個 holder 重試；
                    # 閘門已是自己的（且尚未 done／expired）就冪等重取：補寫 extra（段落 ON CONFLICT 不重複）並把 transmit 推進，回 "ok"。
                    g = conn.execute("SELECT holder, path, version, transmit FROM notice_gate WHERE k=?", (key,)).fetchone()
                    g = dict(g) if g else None
                    if not (g and g.get("holder") == holder and g.get("path") == path and g.get("version") == version
                            and g.get("transmit") in ("not_started", "started")):
                        return "taken"
                    if transmit == "started" and g.get("transmit") == "not_started":
                        conn.execute("UPDATE notice_gate SET transmit=?, updated_at=? WHERE k=? AND holder=?",
                                     (transmit, now, key, holder))
                    if extra is not None:
                        extra(conn)
                    return "ok"
                conn.execute("DELETE FROM notice_gate WHERE k=?", (key,))      # 過期的舊閘門列
                conn.execute("INSERT INTO notice_gate(k,holder,path,version,transmit,ts,updated_at) VALUES(?,?,?,?,?,?,?)",
                             (key, holder, path, version, transmit, now, now))
                if extra is not None:
                    extra(conn)
            return "ok"
        except Exception as e:
            logger.warning(f"claim_gate({key}): {e}（不放行）")
            return "error"

    def gate_info(self, key: str):
        """回傳 (狀態, 內容)：("ok", {...})／("missing", None)／("error", None)。
        舊版 claim_notice 的登記回 path="legacy"、transmit="legacy"（一律視為已嘗試送出）。"""
        try:
            self._ensure_gate()
            with self._conn() as conn:
                row = conn.execute("SELECT ts FROM notice_log WHERE k=?", (key,)).fetchone()
                if not row:
                    return "missing", None
                g = conn.execute("SELECT holder, path, version, transmit, ts, updated_at FROM notice_gate WHERE k=?",
                                 (key,)).fetchone()
            if not g:
                return "ok", {"holder": None, "path": "legacy", "version": None, "transmit": "legacy", "ts": dict(row)["ts"]}
            return "ok", dict(g)
        except Exception as e:
            logger.warning(f"gate_info({key}): {e}")
            return "error", None

    def gate_set(self, key: str, transmit: str, holder: Optional[str] = None, version: Optional[str] = None,
                 conn=None) -> bool:
        """更新傳輸狀態。給 holder 只改自己的；給 version 只改同版本的；給 conn 就在呼叫端的交易內執行（失敗丟例外）。"""
        import time as _t
        sql = "UPDATE notice_gate SET transmit=?, updated_at=? WHERE k=?"
        args = [transmit, int(_t.time()), key]
        if holder is not None:
            sql += " AND holder=?"
            args.append(holder)
        if version is not None:
            sql += " AND version=?"
            args.append(version)
        if conn is not None:
            return (conn.execute(sql, tuple(args)).rowcount or 0) > 0
        try:
            self._ensure_gate()
            with self._conn() as c:
                return (c.execute(sql, tuple(args)).rowcount or 0) > 0
        except Exception as e:
            logger.warning(f"gate_set({key}, {transmit}): {e}")
            return False

    def release_gate(self, key: str, holder: str) -> bool:
        """只撤自己的登記，而且只在還沒開始傳輸（transmit=not_started）時撤。回傳是否撤銷。"""
        try:
            self._ensure_gate()
            with self._conn() as conn:
                cur = conn.execute("DELETE FROM notice_gate WHERE k=? AND holder=? AND transmit='not_started'", (key, holder))
                if (cur.rowcount or 0) <= 0:
                    return False
                conn.execute("DELETE FROM notice_log WHERE k=?", (key,))
            return True
        except Exception as e:
            logger.warning(f"release_gate({key}): {e}")
            return False

    def get_official_volumes(self, code: str, since: str = "2000-01-01") -> Dict[str, int]:
        self._ensure_ov()
        try:
            with self._conn() as conn:
                rows = conn.execute("SELECT bar_date, lots FROM official_volume WHERE code=? AND bar_date>=?", (code, since)).fetchall()
            return {r["bar_date"]: int(r["lots"]) for r in rows}
        except Exception as e:
            logger.warning(f"get_official_volumes: {e}")
            return {}

    def get_daily_closes_recent(self, days: int = 10) -> Dict[str, List]:
        """一次取出全部股票最近幾天的日線收盤（市場廣度用，同一天口徑）。回傳 {ticker: [(bar_date, close), ...] 由舊到新}"""
        try:
            with self._conn() as conn:
                row = conn.execute("SELECT MAX(bar_date) as d FROM ohlcv_bars WHERE tf_key='daily'").fetchone()
                mx = row["d"] if row and row["d"] else None
                if not mx:
                    return {}
                from datetime import datetime as _d, timedelta as _t
                since = (_d.strptime(mx[:10], "%Y-%m-%d") - _t(days=days)).strftime("%Y-%m-%d")
                rows = conn.execute("SELECT ticker, bar_date, close FROM ohlcv_bars WHERE tf_key='daily' AND bar_date>=? ORDER BY ticker, bar_date",
                                    (since,)).fetchall()
            out: Dict[str, List] = {}
            for r in rows:
                out.setdefault(r["ticker"], []).append((r["bar_date"], r["close"]))
            return out
        except Exception as e:
            logger.warning(f"get_daily_closes_recent: {e}")
            return {}

    def upsert_ohlcv_bars(self, ticker: str, tf_key: str, bars: List[Dict]) -> bool:
        """bars: [{date,open,high,low,close,volume[,is_final,session,source,source_time]}, ...]。
        用 UPSERT，同一天重複寫入（例如盤中抓到的當日殘缺K棒，收盤後再抓一次拿到定案數字）
        會直接覆蓋掉舊值，不會產生重複列。
        ★ 2026-11-12 逐棒資料契約階段 1：選帶 is_final/session/source/source_time 四欄；
        未帶＝NULL（誠實「無紀錄」）。覆蓋語意＝整列以最後寫入者為準（官方棒覆蓋 Yahoo
        同日棒時血緣欄位一併更新），設計取捨已記於 DECISION_LOG。
        ★ 2026-12-26 S03：唯一例外——已定案（is_final=1）的棒不被暫定棒（is_final=0）蓋掉。盤中先抓、收盤後才寫入的
        慢執行緒，原本會把定案收盤換回盤中價。定案換定案（官方更正、還原價重抓）與沒有標記的寫入維持原行為。
        ★ 12/30：回傳是否寫入成功（沒有要寫的也算成功）；連續寫不進去由 source_watch 通知站主。"""
        if not bars:
            return True
        from engine import barwatch                     # 12/27：不合理的棒當下記一筆（只記錄，照常寫入）
        barwatch.check(ticker, tf_key, bars)
        try:
            now = datetime.now(timezone.utc).isoformat()
            sql = ("INSERT INTO ohlcv_bars(ticker,tf_key,bar_date,open,high,low,close,volume,updated_at,"
                   "is_final,session,source,source_time) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (ticker,tf_key,bar_date) DO UPDATE SET "
                   "open=EXCLUDED.open,high=EXCLUDED.high,low=EXCLUDED.low,close=EXCLUDED.close,"
                   "volume=EXCLUDED.volume,updated_at=EXCLUDED.updated_at,is_final=EXCLUDED.is_final,"
                   "session=EXCLUDED.session,source=EXCLUDED.source,source_time=EXCLUDED.source_time "
                   "WHERE NOT (COALESCE(ohlcv_bars.is_final,-1)=1 AND COALESCE(EXCLUDED.is_final,-1)=0)")
            with self._conn() as conn:
                conn.executemany(sql, [(ticker, tf_key, b["date"], b["open"], b["high"],
                                        b["low"], b["close"], b["volume"], now,
                                        b.get("is_final"), b.get("session"),
                                        b.get("source"), b.get("source_time")) for b in bars])
        except Exception as e:
            logger.warning(f"upsert_ohlcv_bars {ticker}/{tf_key}: {e}")
            source_watch.outcome("db_bars", False, type(e).__name__)
            return False
        source_watch.outcome("db_bars", True)
        return True

    def get_cached_ohlcv_bars(self, ticker: str, tf_key: str, limit: int = 300) -> List[Dict]:
        """回傳依日期由舊到新排序的K棒清單，最多取最新 limit 根。"""
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT bar_date,open,high,low,close,volume,is_final,session,source,source_time "
                    "FROM ohlcv_bars WHERE ticker=? AND tf_key=? ORDER BY bar_date DESC LIMIT ?",
                    (ticker, tf_key, limit)
                ).fetchall()
            rows = [dict(r) for r in rows]
            rows.reverse()
            return rows
        except Exception as e:
            logger.warning(f"get_cached_ohlcv_bars {ticker}/{tf_key}: {e}")
            return []

    def get_ohlcv_cache_stats(self) -> Dict:
        """給 /api/diagnostics 用：目前快取涵蓋幾檔股票、最舊/最新更新時間，
        讓「快取到底有沒有在運作」這件事可以直接從網站看到，不用查資料庫。
        12/30 正式環境資料庫日誌：整表統計每小時跑一次、每次 6～10 秒，盤中也照跑。Postgres 改成只走主鍵索引：
        每檔各查一筆（最新一根日 K 的更新時間），總根數用資料庫自己的估計值（approx=True，畫面標「約」）。"""
        try:
            with self._conn() as conn:
                if USE_PG:
                    row = conn.execute("""WITH RECURSIVE t AS (
                        (SELECT ticker FROM ohlcv_bars ORDER BY ticker LIMIT 1)
                        UNION ALL
                        SELECT (SELECT b.ticker FROM ohlcv_bars b WHERE b.ticker > t.ticker ORDER BY b.ticker LIMIT 1)
                        FROM t WHERE t.ticker IS NOT NULL)
                        SELECT COUNT(t.ticker) AS tickers,
                               (SELECT GREATEST(reltuples, 0)::bigint FROM pg_class WHERE oid = 'ohlcv_bars'::regclass) AS bars,
                               MAX((SELECT b.updated_at FROM ohlcv_bars b WHERE b.ticker = t.ticker AND b.tf_key = 'daily'
                                    ORDER BY b.bar_date DESC LIMIT 1)) AS last_updated
                        FROM t WHERE t.ticker IS NOT NULL""").fetchone()
                    return {**dict(row), "approx": True}
                row = conn.execute(
                    "SELECT COUNT(DISTINCT ticker) as tickers, COUNT(*) as bars, "
                    "MAX(updated_at) as last_updated FROM ohlcv_bars"
                ).fetchone()
            return dict(row) if row else {"tickers": 0, "bars": 0, "last_updated": None}
        except Exception as e:
            logger.warning(f"get_ohlcv_cache_stats: {e}")
            return {"tickers": 0, "bars": 0, "last_updated": None}

    # ── 月營收歷史（回測用，真實歷史資料）──
    # ★ 新增：2026-09-24——使用者明確要求「用真實資料回測，不要假數據」，
    # 且要求把能補的都補上。原本 fundamentals.fetch_monthly_revenue_map() 只能
    # 抓「當下這個月」的全市場快照，系統裡完全沒有月營收的歷史時間序列，導致
    # 個股基本面硬性過濾這項功能完全沒辦法回測。這裡新增一張表持久化保存從
    # MOPS歷史月營收頁面（t21sc03，見 fundamentals.py 說明）回填抓到的資料，
    # 之後回測時可以用「當下那天，已經公告過的最新一期月營收」做真正的
    # 事後（point-in-time）查詢，不是用未來才會公告的資料回頭作弊。
    def upsert_monthly_revenue_history(self, rows: List[Dict]) -> bool:
        """rows: [{ticker,period,yoy_pct,mom_pct,market}, ...]，period 格式 'YYYY-MM'。回傳是否寫入成功（12/30）。"""
        if not rows:
            return True
        try:
            now = datetime.now(timezone.utc).isoformat()
            if USE_PG:
                sql = ("INSERT INTO monthly_revenue_history(ticker,period,yoy_pct,mom_pct,market,updated_at) "
                       "VALUES(?,?,?,?,?,?) ON CONFLICT (ticker,period) DO UPDATE SET "
                       "yoy_pct=EXCLUDED.yoy_pct,mom_pct=EXCLUDED.mom_pct,market=EXCLUDED.market,"
                       "updated_at=EXCLUDED.updated_at")
            else:
                sql = ("INSERT OR REPLACE INTO monthly_revenue_history"
                       "(ticker,period,yoy_pct,mom_pct,market,updated_at) VALUES(?,?,?,?,?,?)")
            with self._conn() as conn:
                for r in rows:
                    conn.execute(sql, (r["ticker"], r["period"], r.get("yoy_pct"),
                                        r.get("mom_pct"), r.get("market",""), now))
        except Exception as e:
            logger.warning(f"upsert_monthly_revenue_history: {e}")
            return False
        return True

    def get_monthly_revenue_periods_covered(self) -> List[str]:
        """回傳已經回填過的期別清單（'YYYY-MM'），讓回填程式可以跳過已經抓過的
        月份，重跑時不用重複打 MOPS，也不會因為中途失敗就要整個重來。"""
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT DISTINCT period FROM monthly_revenue_history ORDER BY period"
                ).fetchall()
            return [r["period"] for r in rows]
        except Exception as e:
            logger.warning(f"get_monthly_revenue_periods_covered: {e}")
            return []

    def get_revenue_asof(self, ticker: str, max_period: str) -> Optional[Dict]:
        """回傳某檔股票「在 max_period（含）之前，最新一期」的月營收資料——
        對應回測裡「這一天系統看得到的最新已公告營收是哪一期」，見
        fundamentals.check_fundamental_hard_filter_asof() 的申報時間差說明。"""
        try:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT period,yoy_pct,mom_pct FROM monthly_revenue_history "
                    "WHERE ticker=? AND period<=? ORDER BY period DESC LIMIT 1",
                    (ticker, max_period)
                ).fetchone()
            return dict(row) if row else None
        except Exception as e:
            logger.warning(f"get_revenue_asof {ticker}: {e}")
            return None

    # ── 融資餘額每日歷史（回測用，真實歷史資料）──
    # ★ 新增：2026-09-24——同上，原本 data_fetcher.fetch_margin_change() 只從
    # 今天開始持久化「昨天餘額」，完全沒有歷史數列可以回測。這裡改成直接向
    # TWSE MI_MARGN 用歷史日期查詢（已用 WebFetch 實測 date= 參數真的能查到
    # 過去某天的資料，且單一天的回應本身就同時附「前日餘額」跟「今日餘額」，
    # 不需要逐日往前串接），回填出一份「每個交易日的融資餘額日變動%」，
    # 存進這張表供回測直接查表使用。
    def upsert_margin_chg_daily(self, bar_date: str, balance: int, chg_pct: float):
        try:
            now = datetime.now(timezone.utc).isoformat()
            if USE_PG:
                sql = ("INSERT INTO margin_chg_daily_history(bar_date,balance,chg_pct,updated_at) "
                       "VALUES(?,?,?,?) ON CONFLICT (bar_date) DO UPDATE SET "
                       "balance=EXCLUDED.balance,chg_pct=EXCLUDED.chg_pct,updated_at=EXCLUDED.updated_at")
            else:
                sql = ("INSERT OR REPLACE INTO margin_chg_daily_history"
                       "(bar_date,balance,chg_pct,updated_at) VALUES(?,?,?,?)")
            with self._conn() as conn:
                conn.execute(sql, (bar_date, balance, chg_pct, now))
        except Exception as e:
            logger.warning(f"upsert_margin_chg_daily {bar_date}: {e}")

    def get_margin_chg_dates_covered(self) -> List[str]:
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT bar_date FROM margin_chg_daily_history ORDER BY bar_date"
                ).fetchall()
            return [r["bar_date"] for r in rows]
        except Exception as e:
            logger.warning(f"get_margin_chg_dates_covered: {e}")
            return []

    def get_margin_chg_map(self) -> Dict[str, float]:
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT bar_date,chg_pct FROM margin_chg_daily_history"
                ).fetchall()
            return {r["bar_date"]: r["chg_pct"] for r in rows}
        except Exception as e:
            logger.warning(f"get_margin_chg_map: {e}")
            return {}

    # ── 三大法人每日買賣超（多日累積，用來算連續買超／賣超）──
    def _inst_dealer_col(self) -> bool:
        """inst_daily 有沒有 dealer_net 欄（12/28）。加欄位若失敗（鎖住、連線中斷），讀寫照舊用原本的欄位，
        不讓法人資料整批讀寫失敗；沒有時每 10 分鐘最多重試加一次。確認有之後不再查。"""
        if self.__dict__.get("_inst_dealer_ok"):
            return True
        if time.monotonic() - self.__dict__.get("_inst_dealer_at", -1e9) < 600:
            return False
        self._inst_dealer_at = time.monotonic()
        for again in (False, True):
            if again:
                self._migrate_add_column("inst_daily", "dealer_net", "INTEGER")
            try:
                with self._conn() as conn:
                    conn.execute("SELECT dealer_net FROM inst_daily WHERE 1=0").fetchall()
                self._inst_dealer_ok = True
                return True
            except Exception as e:
                logger.warning(f"inst_daily.dealer_net 欄位還不能用，自營商改用張數相減：{type(e).__name__}")
        return False

    def _inst_dealer_sql(self) -> str:
        return inst_dealer.SQL if self._inst_dealer_col() else inst_dealer.SQL_NO_COL

    # ★ 新增：2026-10-06——T86 一次只給單日，連買天數、累計買超都需要歷史，
    # 所以每天收盤後把全市場（上市）外資／投信／三大法人淨買賣超（單位：張）存起來。
    def upsert_inst_daily(self, trade_date: str, rows: Dict) -> int:
        try:
            has = self._inst_dealer_col()
            cols = "trade_date,code,name,foreign_net,trust_net,total_net" + (",dealer_net" if has else "")
            ph = ",".join("?" * (7 if has else 6))
            if USE_PG:
                sql = (f"INSERT INTO inst_daily({cols}) VALUES({ph}) ON CONFLICT (trade_date,code) DO UPDATE SET "
                       "name=EXCLUDED.name,foreign_net=EXCLUDED.foreign_net,"
                       "trust_net=EXCLUDED.trust_net,total_net=EXCLUDED.total_net"
                       + (",dealer_net=EXCLUDED.dealer_net" if has else ""))
            else:
                sql = f"INSERT OR REPLACE INTO inst_daily({cols}) VALUES({ph})"
            todo = []
            for code, v in rows.items():
                dn = v.get("dealer_net")           # 沒給就寫 NULL，不留更正前的舊值（算法見 inst_dealer）
                todo.append((trade_date, code, v.get("name"), int(v.get("foreign_net", 0)),
                             int(v.get("trust_net", 0)), int(v.get("total_net", 0)))
                            + ((int(dn) if dn is not None else None,) if has else ()))
            with self._conn() as conn:
                conn.executemany(sql, todo)            # 1/2：整批送（原本約 2,000 列各一次來回）
        except Exception as e:
            # 12/26 階段 1：同一筆交易，中途失敗會整批回復，實際寫入 0 列；原本回傳「失敗前跑到第幾列」，呼叫端會當成成功
            logger.warning(f"upsert_inst_daily {trade_date}: 寫入失敗，已全部回復：{e}")
            return 0
        return len(todo)

    def get_inst_dates(self, limit: int = 60) -> List[str]:
        """已累積的交易日（新到舊）。"""
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT DISTINCT trade_date FROM inst_daily ORDER BY trade_date DESC LIMIT ?", (limit,)
                ).fetchall()
            return [r["trade_date"] for r in rows]
        except Exception as e:
            logger.warning(f"get_inst_dates: {e}")
            return []

    def get_inst_day(self, trade_date: str) -> Optional[Dict[str, Dict]]:
        """某一交易日（YYYY-MM-DD）已存的全市場三大法人（張）。讀取失敗回 None（與「該日沒有資料」回 {} 分開）。"""
        try:
            dc = "dealer_net" if self._inst_dealer_col() else "NULL AS dealer_net"
            with self._conn() as conn:
                rows = conn.execute(
                    f"SELECT code,name,foreign_net,trust_net,total_net,{dc} FROM inst_daily WHERE trade_date=?",
                    (trade_date,)
                ).fetchall()
            return {r["code"]: {"name": r["name"], "foreign_net": r["foreign_net"], "trust_net": r["trust_net"],
                                "total_net": r["total_net"], "dealer_net": r["dealer_net"]} for r in rows}
        except Exception as e:
            logger.warning(f"get_inst_day {trade_date}: {e}")
            return None

    def get_inst_sums(self, days: List[str]) -> List[Dict]:
        """指定交易日的逐股三大法人累計（張）：f 外資、t 投信、a 合計、d 自營商、n 有資料的天數。在資料庫加總，不把明細讀進記憶體。"""
        if not days:
            return []
        try:
            dsql = self._inst_dealer_sql()
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT code, SUM(foreign_net) AS f, SUM(trust_net) AS t, SUM(total_net) AS a, "
                    f"SUM({dsql}) AS d, COUNT(*) AS n "
                    f"FROM inst_daily WHERE trade_date IN ({','.join('?' * len(days))}) GROUP BY code", tuple(days)).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning(f"get_inst_sums: {type(e).__name__}")
            return []

    def get_inst_since(self, min_date: str, code: Optional[str] = None) -> List[Dict]:
        """code 有給時只讀那一檔（2026-11-14 記憶體稽核：個股頁原本每次讀全市場 20 天約 2.6 萬列、約 13MB 再於 Python 篩選）。"""
        try:
            dc = "dealer_net" if self._inst_dealer_col() else "NULL AS dealer_net"
            with self._conn() as conn:
                if code:
                    rows = conn.execute(
                        f"SELECT trade_date,code,name,foreign_net,trust_net,total_net,{dc} FROM inst_daily "
                        "WHERE trade_date>=? AND code=? ORDER BY trade_date", (min_date, str(code))
                    ).fetchall()
                else:
                    rows = conn.execute(
                        f"SELECT trade_date,code,name,foreign_net,trust_net,total_net,{dc} FROM inst_daily "
                        "WHERE trade_date>=? ORDER BY trade_date", (min_date,)
                    ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning(f"get_inst_since: {e}")
            return []

    def get_market_inst_flow(self, limit: int = 60) -> List[Dict]:
        """全體法人資金流向（像股市同學會）：把已累積的全市場（上市）T86 逐股
        三大法人買賣超，依交易日加總成「整體市場」每日淨買賣超（單位：張）。
        外資／投信直接加總；自營商逐股算法見 inst_dealer（合計 − 外資 − 投信，股數相減後換張）。
        回傳新到舊。n 為當日納入加總的個股數（資料完整度參考）。"""
        try:
            dsql = self._inst_dealer_sql()
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT trade_date, SUM(foreign_net) AS f, SUM(trust_net) AS tr, "
                    f"SUM(total_net) AS t, SUM({dsql}) AS d, COUNT(*) AS n FROM inst_daily "
                    "GROUP BY trade_date ORDER BY trade_date DESC LIMIT ?", (limit,)
                ).fetchall()
            out = []
            for r in rows:
                f = int(r["f"] or 0); tr = int(r["tr"] or 0); t = int(r["t"] or 0)
                out.append({"date": r["trade_date"], "foreign": f, "trust": tr,
                            "dealer": int(r["d"] or 0), "total": t, "n": int(r["n"] or 0)})
            return out
        except Exception as e:
            logger.warning(f"get_market_inst_flow: {e}")
            return []

    def get_inst_raw_debug(self, top: int = 20) -> Dict:
        """站主專用診斷：回傳最新一個交易日的 inst_daily 原始存檔樣貌，
        用來人工核對「法人張數」口徑（確認存進去的是『張』而非『股』）。
        回傳：該日個股筆數、三大法人加總（外資/投信/自營商/合計）、
        以及依 |外資買賣超| 排序的前 N 檔原始列（code/name/foreign/trust/total）。
        單位沿用資料庫既有欄位（upsert_inst_daily 寫入時已換算為張），不做任何加工或臆測。"""
        try:
            dsql = self._inst_dealer_sql()
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT trade_date FROM inst_daily ORDER BY trade_date DESC LIMIT 1"
                ).fetchone()
                if not row:
                    return {"date": None, "rows": 0, "agg": None, "top": []}
                d = row["trade_date"]
                agg = conn.execute(
                    "SELECT SUM(foreign_net) AS f, SUM(trust_net) AS tr, "
                    f"SUM(total_net) AS t, SUM({dsql}) AS d, COUNT(*) AS n FROM inst_daily WHERE trade_date=?", (d,)
                ).fetchone()
                tops = conn.execute(
                    "SELECT code,name,foreign_net,trust_net,total_net FROM inst_daily "
                    "WHERE trade_date=? ORDER BY ABS(foreign_net) DESC LIMIT ?", (d, int(top))
                ).fetchall()
            f = int(agg["f"] or 0); tr = int(agg["tr"] or 0); t = int(agg["t"] or 0)
            return {
                "date": d,
                "rows": int(agg["n"] or 0),
                "unit": "張（upsert 時 T86 股數已÷1000）",
                "agg": {"foreign": f, "trust": tr, "dealer": int(agg["d"] or 0), "total": t},
                "top": [{"code": r["code"], "name": r["name"],
                         "foreign": int(r["foreign_net"] or 0),
                         "trust": int(r["trust_net"] or 0),
                         "total": int(r["total_net"] or 0)} for r in tops],
            }
        except Exception as e:
            logger.warning(f"get_inst_raw_debug: {e}")
            return {"date": None, "rows": 0, "agg": None, "top": [], "error": str(e)}

    # ── 獲利品質（季報毛利率/營業利益率快照，用來算「趨勢」）──
    # ★ 新增：2026-09-28——使用者要求接「獲利品質」評分。TWSE OpenAPI 的季報
    # 端點（opendata/t187ap06_L_ci）每次只回傳「最新一期」數字，沒有歷史序列，
    # 沒辦法從單一次 API 回應算出「毛利率有沒有變差」這種趨勢資訊——所以這裡
    # 每次抓到新一期資料就存一筆快照，等下一季資料進來時，就能跟這裡存的
    # 上一筆比較算出變化量。period 格式固定是「年度Q季別」（例如"115Q2"），
    # 同樣位數下字串排序等同時間排序，可以直接用字串比較/ORDER BY。
    def save_quarterly_margin(self, code: str, period: str,
                               gross_margin_pct: Optional[float], operating_margin_pct: Optional[float],
                               cum_revenue: Optional[float] = None, cum_gross_profit: Optional[float] = None,
                               cum_operating_income: Optional[float] = None,
                               cum_net_income: Optional[float] = None) -> bool:
        """cum_revenue/cum_gross_profit/cum_operating_income 是「累計原始數字」
        （不是比率），用來讓下一季呼叫時反推單季數字（見上方 _init_db() 遷移
        的說明）。舊呼叫端不傳這三個參數時是 None，等於只存比率，沒辦法反推
        單季——這是為了不強制所有呼叫端都要改，但獲利品質這條路徑（唯一
        呼叫端）一定會傳。"""
        try:
            now = datetime.now(timezone.utc).isoformat()
            if USE_PG:
                sql = ("INSERT INTO quarterly_margin_snapshot"
                       "(code,period,gross_margin_pct,operating_margin_pct,"
                       "cum_revenue,cum_gross_profit,cum_operating_income,cum_net_income,updated_at) "
                       "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT (code,period) DO UPDATE SET "
                       "gross_margin_pct=EXCLUDED.gross_margin_pct,"
                       "operating_margin_pct=EXCLUDED.operating_margin_pct,"
                       "cum_revenue=EXCLUDED.cum_revenue,"
                       "cum_gross_profit=EXCLUDED.cum_gross_profit,"
                       "cum_operating_income=EXCLUDED.cum_operating_income,"
                       "cum_net_income=COALESCE(EXCLUDED.cum_net_income,quarterly_margin_snapshot.cum_net_income),"
                       "updated_at=EXCLUDED.updated_at")
            else:
                sql = ("INSERT INTO quarterly_margin_snapshot"
                       "(code,period,gross_margin_pct,operating_margin_pct,"
                       "cum_revenue,cum_gross_profit,cum_operating_income,cum_net_income,updated_at) "
                       "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT (code,period) DO UPDATE SET "
                       "gross_margin_pct=excluded.gross_margin_pct,"
                       "operating_margin_pct=excluded.operating_margin_pct,"
                       "cum_revenue=excluded.cum_revenue,"
                       "cum_gross_profit=excluded.cum_gross_profit,"
                       "cum_operating_income=excluded.cum_operating_income,"
                       "cum_net_income=COALESCE(excluded.cum_net_income,quarterly_margin_snapshot.cum_net_income),"
                       "updated_at=excluded.updated_at")
            with self._conn() as conn:
                conn.execute(sql, (code, period, gross_margin_pct, operating_margin_pct,
                                    cum_revenue, cum_gross_profit, cum_operating_income, cum_net_income, now))
            return True
        except Exception as e:
            logger.warning(f"save_quarterly_margin {code}/{period}: {e}")
            return False

    def get_prev_quarterly_margin(self, code: str, period: str) -> Optional[Dict]:
        """回傳指定股票在 period 之前、最近一筆有紀錄的季度快照，沒有歷史紀錄
        （系統第一次看到這檔股票的季報資料，這是正常情況，不代表有問題）
        回傳 None，呼叫端要把「沒有上一季可比較」跟「有比較、變化量是0」
        分開處理。"""
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM quarterly_margin_snapshot WHERE code=? AND period<? "
                    "ORDER BY period DESC LIMIT 1",
                    (code, period)
                ).fetchall()
            return dict(rows[0]) if rows else None
        except Exception as e:
            logger.warning(f"get_prev_quarterly_margin {code}/{period}: {e}")
            return None

    def get_quarterly_margin_snapshot(self, code: str, period: str) -> Optional[Dict]:
        """精確查某一檔股票、某一個 period（例如"115Q1"）的快照，跟
        get_prev_quarterly_margin()「period之前最近一筆」不同，這裡要求
        完全對上——反推單季數字時（見 fundamentals.py 說明）需要精確指定
        「上一季」跟「上上一季」各自的累計數字，不能用「最近一筆」代替
        （中間可能跳過某一季沒抓到資料，用「最近一筆」會反推出錯誤的
        單季數字）。找不到精確對應的那一季就回傳 None，呼叫端要能處理
        「中間有缺一季資料」這個正常情況。"""
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM quarterly_margin_snapshot WHERE code=? AND period=? LIMIT 1",
                    (code, period)
                ).fetchall()
            return dict(rows[0]) if rows else None
        except Exception as e:
            logger.warning(f"get_quarterly_margin_snapshot {code}/{period}: {e}")
            return None

    def get_monthly_revenue_series(self, code: str, limit: int = 24) -> List[Dict]:
        """某檔近 limit 個月的月營收年增率（YoY）／月增率（MoM）時間序列，依期別由舊到新。
        供個股研究『財務指標』圖使用（period 'YYYY-MM'）。"""
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT period,yoy_pct,mom_pct FROM monthly_revenue_history "
                    "WHERE ticker=? ORDER BY period DESC LIMIT ?", (str(code), int(limit))).fetchall()
            return [dict(r) for r in rows][::-1]
        except Exception as e:
            logger.warning(f"get_monthly_revenue_series {code}: {e}")
            return []

    def get_quarterly_margin_series(self, code: str, limit: int = 12) -> List[Dict]:
        """某檔近 limit 季的「單季」毛利率／營業利益率，依期別由舊到新（period '115Q1'）。
        ★ 2026-12-27：官方季報是年初累計，資料表存的比率也是累計；原本直接當單季顯示（Q2～Q4 都不對）。
        改用累計金額相減反推；缺同年度上一季就留空（None），不拿累計冒充單季。"""
        try:
            from fundamentals import _derive_single_quarter, _otc_margin
            with self._conn() as conn:
                rows = [dict(r) for r in conn.execute(
                    "SELECT period,cum_revenue,cum_gross_profit,cum_operating_income FROM quarterly_margin_snapshot "
                    "WHERE code=? ORDER BY period DESC LIMIT ?", (str(code), int(limit) + 3)).fetchall()]
            cum = {r["period"]: {"revenue": r["cum_revenue"], "gross_profit": r["cum_gross_profit"],
                                 "operating_income": r["cum_operating_income"]} for r in rows}
            out = []
            for r in rows[:int(limit)][::-1]:
                y, _, q = str(r["period"]).partition("Q")
                prev = cum.get(f"{y}Q{int(q) - 1}") if q in ("2", "3", "4") else None
                gm = om = None
                if q == "1" or prev:
                    gm, om = _otc_margin(_derive_single_quarter(cum[r["period"]], prev, int(q)))
                out.append({"period": r["period"], "gross_margin_pct": gm, "operating_margin_pct": om})
            return out
        except Exception as e:
            logger.warning(f"get_quarterly_margin_series {code}: {e}")
            return []

    # ── Telegram 訂閱名單 ──
    # ★ 新增：2026-09-29（跨AI覆核發現，經 grep/Read 驗證屬實）——telegram_bot.py
    # 原本把 free/paid 訂閱名單存在本機檔案 instance/subscribers.json，跟這個
    # 檔案原本要解決的 SQLite 問題是同一類：Render 這個 Web Service 沒有
    # Persistent Disk，每次重新部署容器都會重建，本機檔案會被清空，導致
    # 使用者 /start 訂閱之後，下次部署就被靜默取消訂閱，使用者跟機主都不會
    # 收到任何通知。改存進這個已經是真正持久化的資料庫（Postgres／SQLite雙
    # 後端），跟其他狀態走同一套持久化機制。
    def add_subscriber(self, chat_id: str, tier: str = "free") -> bool:
        try:
            chat_id = str(chat_id)
            now = datetime.now(timezone.utc).isoformat()
            with self._conn() as conn:
                if USE_PG:
                    conn.execute(
                        "INSERT INTO subscribers (chat_id, tier, added_at) VALUES (?, ?, ?) "
                        "ON CONFLICT (chat_id) DO UPDATE SET tier=EXCLUDED.tier",
                        (chat_id, tier, now)
                    )
                else:
                    conn.execute(
                        "INSERT OR REPLACE INTO subscribers (chat_id, tier, added_at) VALUES (?, ?, ?)",
                        (chat_id, tier, now)
                    )
            return True
        except Exception as e:
            logger.warning(f"add_subscriber {chat_id}: {e}")
            return False

    def remove_subscriber(self, chat_id: str) -> bool:
        try:
            chat_id = str(chat_id)
            with self._conn() as conn:
                conn.execute("DELETE FROM subscribers WHERE chat_id=?", (chat_id,))
            return True
        except Exception as e:
            logger.warning(f"remove_subscriber {chat_id}: {e}")
            return False

    def get_subscribers(self) -> Dict[str, List[str]]:
        """回傳 {"free":[...], "paid":[...]}——admin 名單不在這裡存，
        由呼叫端（telegram_bot._load_subscribers）用 TELEGRAM_CHAT_ID
        動態併入，跟原本行為一致。"""
        result = {"free": [], "paid": []}
        try:
            with self._conn() as conn:
                rows = conn.execute("SELECT chat_id, tier FROM subscribers").fetchall()
            for row in rows:
                row = dict(row)
                tier = row.get("tier") or "free"
                result.setdefault(tier, []).append(str(row["chat_id"]))
        except Exception as e:
            logger.warning(f"get_subscribers: {e}")
        return result

    # ── 網頁通知中心（與 Telegram 推播同步記錄）──
    def add_event(self, kind: str, title: str, body: str = "", ticker: str = "") -> bool:
        try:
            now = datetime.now(timezone.utc).isoformat()
            with self._conn() as conn:
                conn.execute(
                    "INSERT INTO events (ts, kind, title, body, ticker) VALUES (?, ?, ?, ?, ?)",
                    (now, kind, title, body, ticker or ""),
                )
            return True
        except Exception as e:
            logger.warning(f"add_event {kind}: {e}")
            return False

    # 2026-12-03 自選股隱私：一般會員只看得到這些「全站公開」的通知類別（白名單，新類別預設不公開）。
    # 自選股衍生的重大訊息／月營收／警示（帶個股代號的 risk）與系統通知（可能含站主追蹤標的或內部錯誤）都只給站主。
    # 2026-12-03 使用者：系統問題、波段訊號與進出場結果都只給站主；會員只收全站性的重大／緊急市場通知
    # （kind='market'，例如大盤急跌急漲、交易制度重大變更）。會員自己的自選股公告走 /api/news/watch（只看自己的）。
    # 2026-12-27 B6：全球標的（Yahoo Finance）改成只通知站主；改版前已存的那些舊公告也不再給會員看（內文都寫了來源）。
    PUBLIC_EVENT_SQL = "(kind = 'market' AND REPLACE(COALESCE(body,''), 'Yahoo Finance', '') = COALESCE(body,''))"

    def get_events(self, limit: int = 60, public_only: bool = False, strict: bool = False) -> List[Dict]:
        try:
            where = f"WHERE {self.PUBLIC_EVENT_SQL} " if public_only else ""
            with self._conn() as conn:
                rows = conn.execute(
                    f"SELECT id, ts, kind, title, body, ticker FROM events {where}ORDER BY ts DESC, id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning(f"get_events: {e}")
            if strict:          # 12/31：通知中心要分辨「沒有公告」與「讀不到」
                raise
            return []

    # ── 觀察清單（後端持久化，跨裝置）──
    def watchlist_get(self) -> List[Dict]:
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT ticker, code, name, note, added_at FROM watchlist ORDER BY added_at DESC"
                ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning(f"watchlist_get: {e}")
            return []

    def watchlist_add(self, ticker: str, code: str = "", name: str = "", note: str = "") -> bool:
        try:
            now = datetime.now(timezone.utc).isoformat()
            with self._conn() as conn:
                if USE_PG:
                    conn.execute(
                        "INSERT INTO watchlist (ticker, code, name, note, added_at) VALUES (?, ?, ?, ?, ?) "
                        "ON CONFLICT (ticker) DO UPDATE SET name=EXCLUDED.name, code=EXCLUDED.code",
                        (ticker, code, name, note, now),
                    )
                else:
                    conn.execute(
                        "INSERT OR REPLACE INTO watchlist (ticker, code, name, note, added_at) VALUES (?, ?, ?, ?, ?)",
                        (ticker, code, name, note, now),
                    )
            return True
        except Exception as e:
            logger.warning(f"watchlist_add {ticker}: {e}")
            return False

    def watchlist_remove(self, ticker: str) -> bool:
        try:
            with self._conn() as conn:
                conn.execute("DELETE FROM watchlist WHERE ticker=?", (ticker,))
            return True
        except Exception as e:
            logger.warning(f"watchlist_remove {ticker}: {e}")
            return False


store = StateStore()


def _rev_series(self, code: str, n: int = 8):
    """某檔最近 n 期的月營收年增／月增（新到舊）。"""
    try:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT period,yoy_pct,mom_pct FROM monthly_revenue_history WHERE ticker=? ORDER BY period DESC LIMIT ?",
                (code, n)).fetchall()
        return [dict(r) for r in rows]
    except Exception as e:
        logger.warning(f"get_revenue_series {code}: {e}")
        return []

try:
    StateStore.get_revenue_series = _rev_series
except NameError:
    pass


def _scan_hist(self, n: int = 5):
    try:
        with self._conn() as conn:
            rows = conn.execute("SELECT scan_date,scanned,signals_found,signals_sent,duration_min,errors,run_id,errors_detail FROM scan_history ORDER BY id DESC LIMIT ?", (n,)).fetchall()
        out = [dict(r) for r in rows]
        for r in out:                               # errors_detail：JSON 還原；壞值/NULL → None（誠實無明細）
            try:
                r["errors_detail"] = json.loads(r["errors_detail"]) if r.get("errors_detail") else None
            except Exception:
                r["errors_detail"] = None
        return out
    except Exception as e:
        logger.warning(f"get_scan_history: {e}")
        return []

StateStore.get_scan_history = _scan_hist


def _read_scan_hist(self, n: int = 5):
    """★ 2026-12-02（Codex 首頁複審）：與 get_scan_history 相同，但區分「讀取失敗」與「沒有資料」。
    回傳 ("ok", rows) 或 ("error", [])。"""
    try:
        with self._conn() as conn:
            rows = conn.execute("SELECT scan_date,scanned,signals_found,signals_sent,duration_min,errors,run_id FROM scan_history ORDER BY id DESC LIMIT ?", (n,)).fetchall()
        return ("ok", [dict(r) for r in rows])
    except Exception as e:
        logger.warning(f"read_scan_history: {e}")
        return ("error", [])

StateStore.read_scan_history = _read_scan_hist
