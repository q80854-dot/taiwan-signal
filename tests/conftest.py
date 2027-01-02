import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
# 測試一律用暫存的 SQLite，不碰正式資料庫
os.environ.pop("DATABASE_URL", None)
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
# 2026-12-04：state_store 讀的是 config.SYSTEM["db_path"]（不看 DB_PATH 環境變數），原本測試會寫進本機
# instance/twstock.db，事件越積越多，造成只在本機失敗的測試（例如會員通知超過 60 筆被擠掉）。這裡一併指到暫存檔。
import config as _cfg  # noqa: E402
_cfg.SYSTEM["db_path"] = os.environ["DB_PATH"]
# 2026-12-06 NEW-10：站主名單只讀 OWNER_EMAILS（原始碼不再寫死）。測試預設一個假的站主帳號；個別測試可再 monkeypatch 覆寫。
os.environ["OWNER_EMAILS"] = "owner-default@example.test"
# 2026-12-08：盤中快照的鉅亨網備援預設關閉（測試不連外網）；要測鉅亨的測試自己 setenv CNYES_FALLBACK=1 並替換抓取函式
os.environ["CNYES_FALLBACK"] = "0"
# 2026-12-27：測試一律不連外網。原本漏了替換抓取函式的測試，在 CI 上會真的去連外部網站、等到逾時（單一測試最久 60 秒），
# 結果也跟著對方的狀態變。這裡把代理指到本機沒有人聽的埠：requests、urllib、curl 都立刻連線失敗；連本機的測試伺服器不受影響。
for _k in ("http_proxy", "https_proxy", "all_proxy"):
    os.environ[_k] = os.environ[_k.upper()] = "http://127.0.0.1:9"
os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost,::1"


# 2027-01-02：正式環境（Postgres）的資料列只能用欄位名取值：row[0] 會出錯、for a, b in row 拿到的是欄位名。SQLite 兩種都行，
# 所以這種錯在測試看不出來（notice_age 因此在正式環境一直讀不到）。這裡讓「程式」讀列時也照 Postgres 的規則，測試檔自己讀不受限。
import sqlite3  # noqa: E402


class _PgLikeRow(sqlite3.Row):
    def _from_app(self):
        f = sys._getframe(2).f_code.co_filename
        return f.startswith(ROOT) and not f.startswith(os.path.join(ROOT, "tests"))

    def __getitem__(self, k):
        if not isinstance(k, str) and self._from_app():
            raise KeyError(f"Postgres 的資料列不能用位置 {k!r} 取值，請用欄位名")
        return super().__getitem__(k)

    def __iter__(self):
        if self._from_app():
            raise TypeError("Postgres 的資料列逐一取出的是欄位名不是值，請用欄位名")
        return super().__iter__()


sqlite3.Row = _PgLikeRow


import pytest


def _block_outbound_for_good():
    """2026-12-27：擋外網改成「整個測試程序期間都有效」。原本只在每個測試期間用 monkeypatch 擋，測試一結束就還原；
    測試留下的背景執行緒（例如 test_perf_load_1220 觸發的月營收備援）之後才連線，會真的打到 mopsov.twse.com.tw。
    匯入 conftest 時就換掉底層的送出函式、不還原；各測試的 monkeypatch 還原後，回到的是這個擋住的版本。
    只放行本機迴路（測試自己開的伺服器）。"""
    from urllib.parse import urlsplit
    local = lambda url: (urlsplit(str(url)).hostname or "") in ("127.0.0.1", "localhost", "::1")
    import requests
    import requests.adapters as ra
    real = ra.HTTPAdapter.send

    def send(self, request, *a, **k):
        if local(request.url):
            return real(self, request, *a, **k)
        raise requests.exceptions.ConnectionError("outbound network disabled in tests")
    ra.HTTPAdapter.send = send
    try:                                    # yfinance 走 curl_cffi，不經過 requests
        import curl_cffi.requests as cr
        real_c = cr.Session.request

        def request(self, method, url, *a, **k):
            if local(url):
                return real_c(self, method, url, *a, **k)
            raise cr.exceptions.ConnectionError("outbound network disabled in tests")
        cr.Session.request = request
    except Exception:
        pass


_block_outbound_for_good()


@pytest.fixture(autouse=True)
def _reset_protect():
    """每個測試前清掉防護層的快取與限流計數，避免互相污染。"""
    try:
        import protect
        protect.clear_cache(); protect._rate.clear(); protect._heavy_rate.clear(); protect._denies.clear(); protect._banned.clear()
    except Exception:
        pass
    _ss = sys.modules.get("state_store")       # 舊版 pytest（<9.2）還原 store._conn 時會留在實例上，蓋掉之後對類別的替換
    if _ss is not None:
        _ss.store.__dict__.pop("_conn", None)
    _app = sys.modules.get("app")              # 公開 API 共用結果（2026-12-03 稽核）：測試間不共用
    if _app is not None and hasattr(_app, "_RESP_CACHE"):
        _app._RESP_CACHE.clear()
        _app._RESP_LOCKS.clear()               # 12/30：瀏覽器測試的伺服器還在算同一頁時，下一個測試會等到逾時；舊的那個釋放時會認出不是自己的
    if _app is not None and hasattr(_app, "_PERF_CACHE"):   # 12/09：/api/state 勝率統計 60 秒快取，測試間不共用
        _app._PERF_CACHE.update(t=0.0, v=None)
    _rt = sys.modules.get("realtime")          # 富果每分鐘共用額度、盤中備援降級狀態與官方昨收快取：測試間不共用（12/08）
    if _rt is not None:
        try:
            _rt._fugle_calls.clear()
            for _v in _rt._bk_health.values():
                _v.update(demoted_until=0.0, why=None, at=None)
            _rt._off_cache.update(day=None, map={}, at=0.0)
            _rt._cn_fut = None
        except Exception:
            pass
    yield


_LLM_SPOOL_DIR = tempfile.mkdtemp()
_LLM_SPOOL_SEQ = [0]


@pytest.fixture(autouse=True)
def _isolate_llm_usage_spool(monkeypatch):
    """AI 用量待補事件的本機暫存檔（llm.py，2026-12-20 D05）：每個測試用自己的檔名，
    前一個測試留下的待補事件不會在後面的測試（或 importlib.reload(llm) 之後）被載回來。"""
    _LLM_SPOOL_SEQ[0] += 1
    monkeypatch.setenv("LLM_USAGE_SPOOL", os.path.join(_LLM_SPOOL_DIR, f"spool_{_LLM_SPOOL_SEQ[0]}.jsonl"))
    yield


@pytest.fixture(autouse=True)
def _reset_learning_rows():
    """策略學習共用的影子訊號列（learning._rows_cache，12/24 穩定度）是模組層快取：每個測試從空的開始，
    避免前一個測試寫入／讀到的列被下一個測試重用。"""
    m = sys.modules.get("learning")
    if m is not None and hasattr(m, "_rows_cache"):
        m._rows_cache.clear()
    yield
    m = sys.modules.get("learning")
    if m is not None and hasattr(m, "_rows_cache"):
        m._rows_cache.clear()


@pytest.fixture(autouse=True)
def _reset_member_revoked():
    """單次登出作廢名單（members._REVOKED，12/24 PR-B）是模組層狀態：前一個測試作廢的 cookie 不可影響後面的測試。"""
    m = sys.modules.get("members")
    if m is not None and hasattr(m, "_REVOKED"):
        # loaded=True：不從（測試間共用的）資料庫載回別的測試作廢的 cookie；要驗證資料庫保存的測試自己改回 False
        m._REVOKED.update(loaded=True, h={}, **{"try": 0.0})
    yield


@pytest.fixture(autouse=True)
def _reset_engine_client():
    """共用抓取入口（engine/client.py）的停手狀態是模組層的：前一個測試讓 FRED 連續逾時，後面的財經日曆測試就會被一起停住（12/29 CI）。"""
    m = sys.modules.get("engine.client")
    if m is not None:
        m.reset()
    yield


_LAST_SEQ = [0]


@pytest.fixture(autouse=True)
def _no_shared_leftovers(request, monkeypatch):
    """12/29：發布排程與上櫃融資券會在資料庫各留一份，測試共用同一個資料庫，不讓前一個測試的內容跑進下一個（專屬測試檔自己換掉存取）。"""
    st = sys.modules.get("state_store")
    if st is not None:
        st.store.last_read_error_at = 0.0                    # 前一個測試故意弄出的讀取失敗，5 秒內不可影響下一個
    if request.node.fspath.basename != "test_failover_1229.py":
        m = sys.modules.get("econ_calendar")
        if m is not None:
            monkeypatch.setattr(m, "_sched_load", lambda: None)
            monkeypatch.setattr(m, "_sched_save", lambda: None)
        c = sys.modules.get("engine.client")
        if c is not None:
            monkeypatch.setattr(c, "AGAIN_WAIT", 0.0)        # 斷線補問的間隔：測試不用真的等
        if c is not None and request.node.fspath.basename != "test_fred_backup_1230.py":
            monkeypatch.setattr(c, "_trip_load", lambda: None)
            monkeypatch.setattr(c, "_trip_save", lambda h, wait: None)
        f = sys.modules.get("fundamentals")
        if f is not None:
            monkeypatch.setattr(f, "_otc_margin_current", lambda max_age=None: None)
            monkeypatch.setattr(f, "_otc_margin_keep", lambda *a: None)
    # 12/30：來源全掛時的「2 分鐘內不重抓」與存進資料庫的上一份，每個測試用自己的
    _LAST_SEQ[0] += 1
    f = sys.modules.get("fundamentals")
    k = sys.modules.get("kept")                       # 1/2：研究統計存下的上一份，不讓前一個測試的結果跑進下一個
    if k is not None and request.node.fspath.basename != "test_owner_0102.py":
        monkeypatch.setattr(k, "get", lambda key: None)
    if f is not None:
        f._cache.pop("valuation_map_fail", None)
        getattr(f, "_pq_short", {}).clear()
    nhold = sys.modules.get("notice_hold")            # 1/2：「短時間很多則合併成一則」的計數是整個程序共用的；專屬測試檔自己打開
    if nhold is not None:
        monkeypatch.setattr(nhold, "take", lambda *a: False)
    tgl = sys.modules.get("tg_layout")                # 深夜靜音看現在幾點：測試固定在白天
    if tgl is not None:
        monkeypatch.setattr(tgl, "_hour", lambda: 12)
    ss = sys.modules.get("site_settings")            # 站主可調設定（12/31）：每個測試從預設值開始
    if ss is not None:
        ss._mem.update(at=0.0, v=None)
    for mod in ("crawler.tune", "crawler.shapes"):   # 抓取時間自動調整、欄位紀錄（12/31）
        m = sys.modules.get(mod)
        if hasattr(m, "reset"):                      # 前一個測試留下的背景執行緒可能正在匯入它（只載入一半）
            m.reset()
    b = sys.modules.get("backup_sources")
    if b is not None:
        b._reset_for_tests()
    d = sys.modules.get("data_fetcher")
    if d is not None and hasattr(d, "_holiday_back"):
        d._holiday_back.clear(); d._vix_kept.clear()
    for mod, key in (("data_fetcher", "_FOREIGN_LAST_KEY"), ("company_info", "_QFIIS_LAST"), ("fundamentals", "_REV_LAST_KEY"),
                     ("data_fetcher", "_VIX_LAST_KEY"), ("data_fetcher", "_HOLIDAY_LAST_KEY"), ("stock_universe", "_NOTICE_KEY"),
                     ("fundamentals", "_VAL_LAST_KEY"), ("fundamentals", "_PQ_LAST_KEY"), ("fundamentals", "_FULL_KEY"), ("last_good", "INDEX_KEY")):
        m = sys.modules.get(mod)
        if m is not None and hasattr(m, key):
            monkeypatch.setattr(m, key, f"t{_LAST_SEQ[0]}_{getattr(m, key)}")
    # 12/31：補抓的「剛試過」時間與背景工作，每個測試從頭算；下午三點後試抓期交所會真的連線，只有期交所自己的測試打開
    import freshness
    freshness._last_try.clear(); freshness._inflight.clear()
    rt = sys.modules.get("realtime")
    if rt is not None:               # 12/31：前面的測試留下的跳閘時間超過 5 分鐘，會讓後面「MIS 暫停中」的測試被判成已到期（跑得慢的機器才會遇到）
        rt._stats["mis_last_trip_at"] = None
    if not request.node.fspath.basename.startswith("test_taifex"):
        monkeypatch.setattr(freshness, "_taifex_rest_due", lambda now: False)
    from crawler import arrivals
    arrivals.reset()
    if request.node.fspath.basename != "test_arrivals_1231.py":
        monkeypatch.setattr(arrivals, "tick", lambda now=None, busy=None: {})
    t = sys.modules.get("taifex")               # 下午三點後「手上已有的」不重抓：前一個測試留下的資料不可以算
    if t is not None:
        t._cache.update(ts=0.0, v=None)
        t._api_block.update(until=0.0, since=None, n=0, loaded=True)     # 1/1：被拒後的停問時間不可以帶到下一個測試
    yield


@pytest.fixture(autouse=True)
def _reset_source_watch():
    """資料來源連續失敗計數（source_watch，2026-12-17）是模組層狀態：前一個測試累積的失敗／已告警，
    會讓後面測試多出一則「已恢復」通知。每個測試前歸零。"""
    try:
        import source_watch
        source_watch._reset_for_tests()
    except Exception:
        pass
    yield


@pytest.fixture(autouse=True)
def _reset_unsent_queue():
    """補送通知佇列（scheduled_jobs._UNSENT 的 DB meta 與 _unsent_mem）是跨測試狀態：前一個測試留下的
    未送出通知，會讓後面測試第一次觸發 _resend_unsent 時多補送一則（等級 warning），污染告警等級斷言。
    2027-01-02：新增測試檔改變 ci_shard 分片後，test_improve_0102 的殘留讓 test_notice_0102 的健檢告警
    等級測試失敗（第一則應為 error，卻先冒出補送的 warning）。比照 _reset_source_watch，每個測試前歸零；
    佇列多半是空的，用 get 檢查、非空才寫，幾乎沒有額外 DB 成本。"""
    try:
        import scheduled_jobs as _sj
        from state_store import store as _store
        _sj._unsent_mem.clear()
        if _store.get_meta(_sj._UNSENT):
            _store.set_meta(_sj._UNSENT, [])
    except Exception:
        pass
    yield


@pytest.fixture(autouse=True)
def _reset_twse_www_cooldown():
    """www.twse.com.tw 失敗冷卻（twse_http._down_until）是模組層狀態，每個測試前歸零。"""
    try:
        import twse_http
        twse_http._down_until = 0.0
        import data_fetcher
        data_fetcher._inst_xcheck_done = False
        data_fetcher._inst_day_memo.clear()
        data_fetcher._INST_RETRY_PAUSE = 0          # 12/08：T86 重試間隔，測試不真的等
    except Exception:
        pass
    # FinMind 的暫停／額度／快取也是模組層狀態（2026-12-01 起多個證交所來源失敗時會改問 FinMind）。
    # 不歸零的話，某個測試觸發的「暫停 5 分鐘」會讓後面測試有時打、有時不打 FinMind，結果隨執行順序變動。
    try:                                          # 2026-12-05：加權指數已結束月份的逐月快取（12 小時）
        import data_fetcher as _dfm
        for _k in [k for k in list(_dfm._cache) if str(k).startswith("twse_idx_m_")]:
            _dfm._cache.pop(_k, None)
    except Exception:
        pass
    try:
        import finmind_data
        finmind_data._blocked_until = 0.0
        finmind_data._token_bad_until = 0.0
        finmind_data._cache.clear()
        finmind_data._calls.clear()
        finmind_data._boot_loaded = True          # 不從測試資料庫載回上一個測試留下的暫停狀態
        finmind_data._level_denied.clear()
    except Exception:
        pass
    # MIS 全域節流（realtime._MIS_MIN_INTERVAL）在測試中設為 0，避免拖慢；專門的測試自行設定
    try:
        import realtime
        realtime._MIS_MIN_INTERVAL = 0
        realtime._mis_last_req = 0.0
        realtime._stats["mis_trips"] = 0
    except Exception:
        pass
    yield


@pytest.fixture(autouse=True)
def _hermetic_network_and_caches(monkeypatch):
    """讓測試完全不打真實外網，並清掉會跨測試污染的模組快取。

    ★ 2026-10-15：CI 曾出現 test_company_info 間歇性失敗（本機永遠通過）。根因是部分測試會打
    /api/instruments，而個股端點改成並行抓取後，在 CI（有部分網路、逾時很慢）會留下仍卡在真實
    HTTP 的背景執行緒，稍後回來把共用的 company_info._cache 覆寫成真實/None 值，污染後面的
    company_info 測試。本機因為完全沒有外網，抓取瞬間失敗、不會有殘留執行緒，所以不會重現。
    這裡讓真實外網請求『瞬間失敗』（等同本機行為、也讓 CI 更快），並在每個測試前後清掉
    company_info 的模組快取，從根本消除這類跨測試污染。各測試自己 monkeypatch 的
    `模組.requests.get=fake` 是直接替換函式、不經過這層，不受影響。"""
    try:
        import requests.adapters
        def _blocked_send(self, *a, **k):
            raise requests.exceptions.ConnectionError("outbound network disabled in tests")
        monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", _blocked_send, raising=False)
    except Exception:
        pass
    try:                                    # 12/27：yfinance 走 curl_cffi，不經過 requests
        import curl_cffi.requests as _cr
        def _blocked_cffi(self, *a, **k):
            raise _cr.exceptions.ConnectionError("outbound network disabled in tests")
        monkeypatch.setattr(_cr.Session, "request", _blocked_cffi)
    except Exception:
        pass
    try:
        import company_info
        company_info._cache.clear()
        monkeypatch.setattr(company_info, "_RETRY_SLEEP", 0, raising=False)   # 2026-12-02：官方端點重試不等待
    except Exception:
        company_info = None
    try:
        import fundamentals
        monkeypatch.setattr(fundamentals, "_RETRY_SLEEP", 0, raising=False)
    except Exception:
        pass
    import state_store
    state_store._unread_meta.clear()
    try:   # 2027-01-01：外網全擋時，櫃買清單每次重試白等 5 秒（一次 20 秒以上），線上檢查因此拖到快超時
        import market_extras
        monkeypatch.setattr(market_extras, "TPEX_RETRY_WAIT", 0, raising=False)
        monkeypatch.setattr(market_extras, "AGAIN_PAUSE", 0, raising=False)
    except Exception:
        pass
    try:   # 2026-12-02：官方掛牌總表是模組層狀態，每個測試從空表開始、不打網路
        import stock_universe
        monkeypatch.setattr(stock_universe, "_master", {"at": 4102444800.0, "map": {}, "loaded": True, "building": False},
                            raising=False)
    except Exception:
        pass
    _app = sys.modules.get("app")          # 2026-12-04：/api/positions 結果共用 15 秒，每個測試從空快取開始
    if _app is not None and hasattr(_app, "_POS_CACHE"):
        _app._POS_CACHE.update(at=0.0, data=None)
    yield
    try:
        if company_info is not None:
            company_info._cache.clear()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _reset_run_leases_and_slot_marks():
    """2026-12-02 跨實例執行權：測試會在同一個真實日期重複跑同一時段，先清掉時段完成標記與租約，避免測試互相影響。"""
    try:
        from state_store import store
        with store._conn() as conn:
            conn.execute("DELETE FROM meta WHERE key LIKE 'scan_slot_done:%' OR key = 'scheduler_tick' "
                         "OR key LIKE 'learning_backup%'")   # 每月備份狀態（本月已完成、Gmail 已寄、嘗試次數）不跨測試
            try:   # 2026-12-04：每月備份的執行鎖（10 分鐘）不跨測試
                conn.execute("DELETE FROM notice_log WHERE k LIKE 'backup_run:%'")
            except Exception:
                pass
            try:
                conn.execute("DELETE FROM run_lease")
            except Exception:
                pass
    except Exception:
        pass
    yield


@pytest.fixture(autouse=True)
def _no_finmind_usage_refresh(monkeypatch):
    """FinMind 官方用量查詢（#64）在背景執行緒呼叫 requests.get；測試會替換 requests.get，
    背景刷新若同時跑就會打到假的 get、干擾其他測試的呼叫順序。測試預設不刷新，
    需要驗證刷新的測試自行呼叫 _refresh_official_usage()。"""
    try:
        import finmind_data as _fd
        monkeypatch.setattr(_fd, "_UI_SNAP", None, raising=False)
        monkeypatch.setitem(_fd._UI, "at", float("inf"))
        monkeypatch.setitem(_fd._UI, "busy", False)
        monkeypatch.setitem(_fd._UI, "error", None)
    except Exception:
        pass
    yield


@pytest.fixture(autouse=True)
def _clear_typhoon_removed_dates():
    """12/06 fetch5：「官方行情確認有成交」的日子刻意換日不清（_typhoon_past["removed"]），
    測試之間要清掉，避免前一個測試的日期影響下一個。"""
    m = sys.modules.get("data_fetcher")
    if m is not None and hasattr(m, "_typhoon_past"):
        m._typhoon_past.pop("removed", None)
    yield
    m = sys.modules.get("data_fetcher")
    if m is not None and hasattr(m, "_typhoon_past"):
        m._typhoon_past.pop("removed", None)


@pytest.fixture(autouse=True)
def _reset_backup_health():
    """盤中備援來源的健康狀態（降級期限）與鉅亨冷卻是模組層狀態，每個測試前歸零。"""
    for name, attr in (("realtime", "_bk_health"),):
        m = sys.modules.get(name)
        if m is not None and hasattr(m, attr):
            for v in getattr(m, attr).values():
                v.update(demoted_until=0.0, why=None, at=None)
    m = sys.modules.get("cnyes_quotes")
    if m is not None:
        m._block.update(until=0.0, why=None)
    m = sys.modules.get("realtime")                 # 2026-12-09：當天除權除息名單（無漲跌幅 ETF 參考價確認）每個測試從未載入開始
    if m is not None and hasattr(m, "_exdiv_today"):
        m._exdiv_today.update(day=None, codes=None, at=0.0)
        th = m._exdiv_job.get("th")
        if th is not None:
            th.join(2)
        m._exdiv_job["th"] = None
        m._exdiv_src["at"] = None
    if m is not None and hasattr(m, "_last_tick"):     # 2026-12-10：每檔最近採用的成交時間（備援不得倒退）
        m._last_tick.update(day=None, sec={})
    if m is not None and hasattr(m, "_yix_block"):     # 2026-12-16：Yahoo 指數備援限流冷卻
        m._yix_block.update(until=0.0, why=None)
    m = sys.modules.get("yahoo_quotes")             # 2026-12-09：掃完類股仍找不到的代號記錄
    if m is not None and hasattr(m, "_absent"):
        m._absent.clear()
        m._absent_hit.clear()
        if hasattr(m, "_deferred"):                  # 2026-12-16：沒掃完的暫緩紀錄
            m._deferred.clear()
    yield


@pytest.fixture(autouse=True)
def _no_gemini_fallback_discovery(monkeypatch):
    """2026-12-16：Gemini 備用模型清單預設為「剛查過、沒有」，測試不連外網；也不吃開發環境的 GEMINI_FALLBACK_MODEL。"""
    import llm as _llm
    monkeypatch.delenv("GEMINI_FALLBACK_MODEL", raising=False)
    _llm._gfb.update(next_at=float("inf"), models=[])
    yield
    _llm._gfb.update(next_at=float("inf"), models=[])


# ★ 2026-12-20 外部審查 U05：瀏覽器測試（node＋playwright）沒裝時會「略過」，CI 綠燈看不出它有沒有真的執行。
#   · 一律在結尾印出瀏覽器測試的通過／失敗／略過數（略過＝未驗證）。
#   · 設 REQUIRE_BROWSER=1（CI 的瀏覽器工作）時，因找不到瀏覽器而略過的測試改判失敗，不讓「未驗證」顯示成綠燈。
#   判斷方式：skipif 原因含「playwright」的測試（各瀏覽器測試檔共用同一句「需要 node＋playwright」）。
_BROWSER_STATS = {"passed": 0, "failed": 0, "skipped": 0}


def _is_browser_test(item):
    return any("playwright" in str(m.kwargs.get("reason", "")) for m in item.iter_markers("skipif"))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if not _is_browser_test(item):
        return
    if rep.skipped and rep.when == "setup":
        if os.environ.get("REQUIRE_BROWSER") == "1":
            why = rep.longrepr[2] if isinstance(rep.longrepr, tuple) and len(rep.longrepr) == 3 else str(rep.longrepr)
            rep.outcome = "failed"
            rep.longrepr = f"必要的瀏覽器測試沒有執行（未驗證）：REQUIRE_BROWSER=1，但測試被略過（{why}）"
            _BROWSER_STATS["failed"] += 1
        else:
            _BROWSER_STATS["skipped"] += 1
    elif rep.when == "call":
        _BROWSER_STATS["passed" if rep.passed else "failed"] += 1
    elif rep.failed:
        _BROWSER_STATS["failed"] += 1


def pytest_terminal_summary(terminalreporter):
    s = _BROWSER_STATS
    if any(s.values()):
        terminalreporter.write_line(f"瀏覽器測試（node＋playwright）：通過 {s['passed']}、失敗 {s['failed']}、略過 {s['skipped']}"
                                    + ("（略過＝未驗證）" if s["skipped"] else ""))


_LEFT_PACKS = []          # 前面測試留在背景、還沒抓完的個股資料包（見 settled_pack）


@pytest.fixture(autouse=True)
def _req_budget_isolation():
    """2026-12-20 載入效能（req_budget）：網頁等待上限與背景單一航班是模組層狀態。
    · 既有功能測試照舊拿完整結果：等待上限放大（tests/test_perf_load_1220.py 自己設回 1 倍量測真實上限）。
    · 每個測試前清掉「進行中」表與記住的結果，不讓前一個測試的背景工作（替身函式）被下一個測試接手。"""
    try:
        import req_budget
        req_budget.SCALE = 1000.0
        with req_budget._LOCK:
            _LEFT_PACKS[:] = [f for f in _LEFT_PACKS + [f for k, f in req_budget._INFLIGHT.items() if k.startswith("fmstock")] if not f.done()]
            req_budget._INFLIGHT.clear()
            req_budget._SLOW.clear()
    except Exception:
        req_budget = None
    # 12/20 整合：/api/freshness 判定資料落後時會在背景補抓（freshness.kick_background，真的連外部來源）。
    # 載入效能改版後，前面測試留下的舊清單會被照實判定為落後；那條補抓在沙箱裡連期交所、重試中佔住 taifex 的刷新鎖，
    # 之後寫回快取還會污染後面的期交所測試。比照「測試環境不啟動開機背景工作」：每個測試開始時把節流時間設為現在，
    # 網頁端點不會在測試中觸發真的補抓；要測補抓本身的測試（test_freshness）會自己重設 _bg
    try:
        import freshness as _fr
        if isinstance(getattr(_fr, "_bg", None), dict) and not _fr._bg.get("running"):
            _fr._bg["last"] = __import__("time").time()
    except Exception:
        pass
    for name, attrs in (("app", ("_VIEW_LAST",)), ("data_fetcher", ("_INDEX_LAST_GOOD", "_STATS_LAST_GOOD"))):
        m = sys.modules.get(name)
        for a in attrs:
            if m is not None and isinstance(getattr(m, a, None), dict):
                getattr(m, a).clear()
    if "last_good" in sys.modules:
        sys.modules["last_good"].clear()
    yield
    if req_budget is not None:
        req_budget.SCALE = 1000.0


@pytest.fixture
def settled_pack(_req_budget_isolation):
    """等前面測試（多半是瀏覽器測試）留在背景的個股資料包抓完再開始：它會寫同一份 official_pack 快取，
    中途寫入會讓後面的測試讀到別人的結果（12/27）。"""
    import concurrent.futures as cf
    cf.wait(_LEFT_PACKS, timeout=120)
    yield


def _watch_keys():
    m = sys.modules.get("members")
    if m is None:
        return None
    try:
        with m._store()._conn() as conn:
            return {(r["sub"], r["grp"], r["code"]) for r in conn.execute("SELECT sub, grp, code FROM member_watch").fetchall()}
    except Exception:                              # 這個測試檔沒有用到會員資料表
        return set()


@pytest.fixture(autouse=True, scope="module")
def _drop_watch_rows_of_this_file():
    """測試共用同一個資料庫：一個檔加的假會員自選股，跑完就刪，否則「全站最多人加入的股票」會被前面的檔影響（12/29）。"""
    before = _watch_keys() or set()
    yield
    extra = (_watch_keys() or set()) - before
    if extra:
        with sys.modules["members"]._store()._conn() as conn:
            for k in extra:
                conn.execute("DELETE FROM member_watch WHERE sub=? AND grp=? AND code=?", k)


@pytest.fixture(autouse=True)
def _many_seats(monkeypatch):
    """會員上限 30 位（12/31）：整套測試共用資料庫會累積很多測試帳號，這裡放寬；上限本身由 tests/test_member_cap_1230.py 測。"""
    m = sys.modules.get("members")
    if m is not None:
        monkeypatch.setattr(m, "member_cap", lambda: 10 ** 6)
    yield


EXIT_WAIT = float(os.environ.get("TEST_EXIT_WAIT", "90"))


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    """2026-12-31：測試都跑完、程序卻不結束（CI 發生過兩次，空等到 20 分鐘上限才被中止，也看不出原因）。
    超過 EXIT_WAIT 秒還沒結束，就把每個執行緒停在哪一行印出來，並以失敗結束。"""
    import faulthandler
    try:
        faulthandler.dump_traceback_later(EXIT_WAIT, exit=True, file=sys.__stderr__)
    except Exception:
        pass
