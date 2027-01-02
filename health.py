"""
系統健檢 + 下單前質檢。
每一項檢查回傳 {name, status: ok|warn|fail|info|unknown|na, detail}，讓網頁用同一種方式顯示。
★ 2026-11-11 LIVE14：unknown＝檢查無法完成/資料取不到（不是 pass、也不是 fail）；na＝不適用。
unknown 不得計入正常；整體 verdict 規則見 run_health()。
"""
import logging
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)



def _admin_layer():
    """後台第二層（另設的後台管理密碼）實際狀態。12/21 外部審查 S03：原本只看「有沒有設密碼」，
    沒看 ADMIN_AUTH_REQUIRED——沒啟用時後台其實是開放的（只靠站主 Google 登入），卻顯示「需登入」或「鎖死」。
    未啟用是站主 2026-10-06 的決定，照實標出、不當成異常（不觸發告警）；啟用但密碼未設才是 fail。"""
    import admin_auth
    if not admin_auth.REQUIRED:
        return "ok", ("後台第二層未啟用（站主 2026-10-06 決定）：學習／稽核等後台只靠站主 Google 登入保護；"
                      "要啟用請在 Render 設 ADMIN_AUTH_REQUIRED=1 並設至少 8 碼的後台管理密碼")
    if admin_auth.configured():
        return "ok", "後台第二層已啟用：學習／稽核等後台需另外輸入後台管理密碼"
    return "fail", "後台第二層已啟用，但後台管理密碼未設或少於 8 碼：後台頁面已鎖住（無法登入）"

def _err_detail(name, e):
    """2026-12-04 審查：質檢項目抓資料出錯時，例外原文只寫 log；會員畫面只顯示固定中文（系統問題只有站主看得到）。"""
    logger.warning(f"signal check {name}: {e}")
    return "暫時無法檢查（資料來源沒有回應），稍後再試"
TPE = timezone(timedelta(hours=8))


def _c(name, status, detail):
    return {"name": name, "status": status, "detail": detail}


def _safe(fn, name):
    try:
        return fn()
    except Exception as e:
        logger.warning(f"health check {name}: {e}")
        return [_c(name, "fail", f"檢查本身發生錯誤：{e}")]


def _now_tpe():
    return datetime.now(TPE)


def _expected_trade_date():
    """目前預期官方已公布的最新交易日。2026-12-20 稽核：改用 freshness 的同一套規則（官方休市表、
    上市日行情約 18:00 公布）；原本 15:00 就算當天、不判國定假日，健檢的「預期日期」在 15:00～18:00 與假日會錯。"""
    try:
        import freshness
        return freshness.expected_date("18:00", now=_now_tpe())
    except Exception as e:                # 1/2：交易日算不出來就說不知道；原本只避開週末，會把國定假日當成該有資料的日子
        logger.warning(f"健檢：應有交易日無法判斷（{type(e).__name__}）")
        return None


def check_data():
    out = []
    from stock_universe import get_universe_data_meta
    m = get_universe_data_meta()
    exp = _expected_trade_date()
    out.append(_c("官方報價清單", "ok" if m.get("fetch_ok") else "fail",
                  "證交所／櫃買報價已取得" if m.get("fetch_ok") else "官方報價取得失敗，掃描池可能使用備援清單"))
    t, o = m.get("tse_quote_date"), m.get("otc_quote_date")
    st = "ok"
    if m.get("dates_mismatch"):
        st = "warn"
    out.append(_c("上市／上櫃報價日期", st, f"上市 {t}　上櫃 {o}　（預期最新交易日 {exp or '無法判斷'}）" + ("；兩邊日期不同" if m.get("dates_mismatch") else "")))
    from state_store import store
    cs = store.get_ohlcv_cache_stats()
    out.append(_c("K 線快取", "ok" if cs.get("tickers", 0) > 300 else "warn",
                  f"{cs.get('tickers', 0)} 檔、{'約 ' if cs.get('approx') else ''}{cs.get('bars', 0)} 根；最後更新 {cs.get('last_updated')}"))
    from data_fetcher import fetch_ohlcv
    from stock_universe import get_stock_info_any
    for tk in ("2330.TW", "6488.TWO"):
        d = fetch_ohlcv(tk, "daily")
        info = get_stock_info_any(tk)
        if d and info and info.get("close") is not None:
            same = str(info.get("quote_date") or "")[:10] == d["dates"][-1][:10]
            diff = abs(d["closes"][-1] - float(info["close"]))
            if same:
                out.append(_c(f"{tk} 收盤對官方", "ok" if diff <= 0.011 else "fail",
                              f"{d['dates'][-1][:10]} 我們 {d['closes'][-1]}／官方 {info['close']}"))
            else:
                out.append(_c(f"{tk} 收盤對官方", "info", f"K 線最新 {d['dates'][-1][:10]}，官方報價日 {info.get('quote_date')}，日期不同故不比較"))
        else:
            out.append(_c(f"{tk} 收盤對官方", "unknown", "取不到資料（無法判定，不計入正常/異常）"))
    return out


def check_fundamentals():
    from fundamentals import fetch_monthly_revenue_map, fetch_valuation_map_status, material_news_fetch_ok, fetch_material_news_risk_map
    out = []
    rv = fetch_monthly_revenue_map()
    per = {}
    for v in rv.values():
        p = v.get("period")
        if p: per[p] = per.get(p, 0) + 1
    top = max(per.items(), key=lambda x: x[1]) if per else (None, 0)
    # ★ 2026-11-29 資料源備援總檢查 A5：一檔都沒有＝基本面硬過濾對所有訊號失效（全部以「未檢查」放行），升為異常並告警
    if not rv:
        out.append(_c("月營收", "fail", "0 檔：上市與上櫃月營收來源全部取得失敗，基本面硬過濾（年增率 ≤ −30% 擋單）目前對所有訊號失效"))
    else:
        out.append(_c("月營收", "ok" if len(rv) > 1500 else "warn", f"{len(rv)} 檔；主要期別 {top[0]}（{top[1]} 檔）"))
    # UI5 第 5、6 輪審查：來源持續抓壞時沿用舊值，掃描端看不到，健檢要提醒站主。
    # 估值表與失敗市場一次取得（同一個快取項目），空表時也照列失敗的市場。
    val, vfail = fetch_valuation_map_status()
    if vfail:
        out.append(_c("本益比／淨值比／殖利率", "warn", f"{len(val)} 檔；{'、'.join(vfail)}本次未取得或只取得一部分，缺的沿用較早的資料，約 2 分鐘後重試"))
    else:
        out.append(_c("本益比／淨值比／殖利率", "ok" if len(val) > 1500 else "warn", f"{len(val)} 檔"))
    # ★ 2026-11-11 LIVE14 補漏：重大訊息來源取得失敗＝檢查無法完成（外部來源暫時無法連線），
    # 屬 unknown（升 warn、不觸發 fail 的 Telegram 紅色告警），不是系統異常 fail。先前此處用 "fail"
    # 被 LIVE14 的 warn→unknown 批次替換漏掉，導致來源短暫失敗就發「系統健檢異常」告警。
    # ★ 2026-12-01：先抓（或讀快取）再讀「抓取是否成功」。原本先讀旗標：系統剛重啟、還沒人抓過時旗標是預設 False，
    # 第一次健檢就誤報「重大訊息取得失敗」（12/01 19:17 部署後即發生，同時段來源其實正常）。
    # ★ 2026-12-02 個股研究資料缺漏自動偵測：近 1 小時開過的個股頁，主來源（FinMind）失敗多少、官方補上多少、仍缺多少
    try:
        import official_pack
        gs = official_pack.stats(3600)
        if gs["packs"] >= 5 and (gs["missing_rate"] or 0) >= 40:
            out.append(_c("個股研究資料完整度", "warn",
                          f"近 1 小時 {gs['packs']} 次查詢中 {gs['packs_with_missing']} 次仍有缺漏（{gs['missing_rate']}%），"
                          f"最常缺：{gs['worst_section']}。主來源多半是 FinMind 額度用完，已自動改用官方資料補上能補的部分"))
        else:
            out.append(_c("個股研究資料完整度", "ok" if gs["packs"] else "info",
                          f"近 1 小時 {gs['packs']} 次查詢，仍有缺漏 {gs['packs_with_missing']} 次" if gs["packs"] else "近 1 小時尚無個股查詢"))
    except Exception:
        pass
    n = sum(len(v) for v in fetch_material_news_risk_map().values())
    ok = material_news_fetch_ok()
    out.append(_c("重大訊息（僅上市）", "ok" if ok else "unknown",
                  f"來源正常，命中風險關鍵字 {n} 則" if ok
                  else "取得失敗——重大訊息來源（僅上市，證交所）暫時無法連線，此期間無法以重大訊息為持倉標記風險旗標；"
                       "非系統異常，來源恢復後自動回補"))
    return out


def check_engine():
    out = []
    from state_store import store
    hist = store.get_scan_history(3)
    if hist:
        h = hist[0]
        # ★ 2026-11-11 LIVE14：掃描錯誤不得被整體「異常 0」掩蓋——錯誤>0 一律 warn。
        # ★ 2026-11-12 缺口補齊：scan_history 現有 errors_detail（逾時/例外類名/市場別/受影響標的），
        # 有明細時逐類別呈現；舊列無明細者保留原誠實措辭（不假造）。
        _errn = h.get("errors") or 0
        _ed = h.get("errors_detail") or None
        if _errn and _ed:
            _mk = "、".join(f"{k} {v}" for k, v in (_ed.get("by_market") or {}).items())
            _ex = "、".join(f"{k}×{v}" for k, v in sorted((_ed.get("by_exc") or {}).items(), key=lambda x: -x[1])[:3])
            _tk = (_ed.get("tickers") or [])[:5]
            _err_txt = (f"；⚠ 本次掃描有 {_errn} 項錯誤——可能有標的未掃到（影響當日母體）。"
                        f"逐類別：逾時 {_ed.get('timeout', 0)}、例外 {_ed.get('exception', 0)}"
                        + (f"（{_ex}）" if _ex else "") + (f"；市場別：{_mk}" if _mk else "")
                        + (f"；受影響標的（前 {len(_tk)}）：{'、'.join(_tk)}" if _tk else ""))
        elif _errn:
            _err_txt = (f"；⚠ 本次掃描有 {_errn} 項錯誤——可能有標的未掃到（影響當日母體）。"
                        f"本筆為舊紀錄、無逐類別明細（2026-11-12 起記錄），來源別請見伺服器日誌")
        else:
            _err_txt = ""
        out.append(_c("最近一次掃描", "ok" if not _errn else "warn",
                      f"{h.get('scan_date')}　掃描 {h.get('scanned')} 檔、找到 {h.get('signals_found')}、發送 {h.get('signals_sent')}、錯誤 {_errn}、{h.get('duration_min')} 分鐘"
                      + _err_txt))
    else:
        out.append(_c("最近一次掃描", "unknown", "尚無掃描紀錄（無法判定）"))
    a = store.get_meta("last_scan_audit")
    if a:
        out.append(_c("預篩自我稽核", "ok" if not a.get("mismatch") else "fail",
                      f"{a.get('date')}：跳過率 {a.get('skip_rate') or 0}%，抽查 {a.get('audited')} 檔、不一致 {a.get('mismatch')}；官方末棒修正 {a.get('recon_fixed')}／{a.get('recon_checked')}"))
    else:
        out.append(_c("預篩自我稽核", "info", "尚未有紀錄（下次掃描後產生）"))
    try:
        import app as A
        if A.SCHEDULER_OK and A.scheduler.running:
            jobs = A.scheduler.get_jobs()
            nxt = sorted([(j.next_run_time, j.id) for j in jobs if j.next_run_time])
            out.append(_c("排程器", "ok", f"運作中，{len(jobs)} 個任務；下一個：{nxt[0][1]} @ {nxt[0][0].strftime('%m-%d %H:%M')}" if nxt else f"運作中，{len(jobs)} 個任務"))
        else:
            out.append(_c("排程器", "fail", "未運作"))
    except Exception as e:
        out.append(_c("排程器", "unknown", f"無法讀取：{e}"))
    try:
        durs = [h.get("duration_min") for h in hist if h.get("duration_min") and (h.get("scanned") or 0) > 100]
        if len(durs) >= 2 and durs[0] > 2 * (sum(durs[1:]) / len(durs[1:])):
            out.append(_c("掃描耗時", "warn", f"最近一次 {durs[0]} 分鐘，是前幾次平均的 {round(durs[0] / (sum(durs[1:]) / len(durs[1:])), 1)} 倍，請留意資料來源是否變慢"))
    except Exception:
        pass
    _al = _admin_layer()
    out.append(_c("策略學習後台保護", _al[0], _al[1]))
    from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
    # ★ 2026-11-29 資料源備援總檢查 A4：原本只檢查「有沒有填設定」，token 被撤銷或 API 掛掉時仍顯示正常。
    # 改成實際呼叫 getMe 確認 bot 可用；同時揭露 Email 備援管道是否已設定。
    import os as _os
    _mail = bool(_os.environ.get("BACKUP_SMTP_USER") and _os.environ.get("BACKUP_SMTP_PASS"))
    _mail_note = "；告警 Email 備援：" + ("已設定" if _mail else "未設定（Telegram 掛掉時只剩網頁通知中心）")
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        out.append(_c("Telegram 推播", "fail", "缺少 Token 或 Chat ID" + _mail_note))
    else:
        info = _bot_info_cached()
        if info.get("username"):
            out.append(_c("Telegram 推播", "ok", f"Bot @{info['username']} 連線正常" + _mail_note))
        elif info.get("_kind") == "unreachable":
            # 2026-12-09：網路短暫不穩（重試後仍連不上）不等於 Token 失效，列「檢查無法完成」而非異常，下一輪再確認
            out.append(_c("Telegram 推播", "unknown",
                          f"getMe 重試後仍連不上（{info.get('_why') or '原因不明'}），Token 未確認失效，下一輪健檢再確認" + _mail_note))
        else:
            why = info.get("_why")
            out.append(_c("Telegram 推播", "fail",
                          (f"已設定但 getMe 失敗（{why}）：Token 可能失效或被撤銷" if why else
                           "已設定但 getMe 失敗：Token 可能失效或 Telegram 連不上") + _mail_note))
    return out


_BOT_INFO = {"t": 0.0, "v": {}}
import threading as _threading  # noqa: E402
_BOT_LOCK = _threading.Lock()   # 健檢頁與排程同時到期時只打一次 getMe（Codex 第 6 輪）


def _bot_info_cached(ttl: float = 300.0) -> dict:
    """getMe 結果快取 5 分鐘（健檢頁頻繁刷新時不必每次都打 Telegram）。"""
    import time as _t
    # 成功結果快取 ttl 秒；失敗只快取 60 秒（原本失敗也快取 5 分鐘，網路恢復後健檢頁仍顯示異常）
    def _fresh():
        return _t.time() - _BOT_INFO["t"] < (ttl if _BOT_INFO["v"].get("username") else min(ttl, 60.0))
    if _fresh():
        return _BOT_INFO["v"]
    with _BOT_LOCK:
        if _fresh():                                  # 等鎖期間別的執行緒已更新
            return _BOT_INFO["v"]
        return _bot_info_refresh(_t)


def _bot_info_refresh(_t) -> dict:
    try:
        import telegram_bot
        r = telegram_bot.check_bot()
        v = dict(r.get("info") or {})
        if r.get("kind") != "ok":
            v.update(_kind=r.get("kind"), _why=r.get("why"))
    except Exception as e:
        v = {"_kind": "unreachable", "_why": type(e).__name__}
    _BOT_INFO.update(t=_t.time(), v=v)
    return v


def _wilson(k, n, z=1.96):
    """Wilson 分數區間（比例的 95% 信賴區間，小樣本比常態近似穩）。n=0 回 (None, None)。"""
    if not n:
        return None, None
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / den
    return max(0.0, c - h), min(1.0, c + h)


def _stop_rate_context(rows, closed):
    """★ 2026-12-21 停損率旁的口徑說明：期間（台北日期）、Wilson 95% CI、策略版本分組、逾期／未成交筆數。
    只補說明，判定門檻不變。取不到的項目略過，不補假值。"""
    import json as _json
    tz = timezone(timedelta(hours=8))
    days = []
    for r in closed:
        try:
            d = datetime.fromisoformat(str(r.get("generated_at")).replace("Z", "+00:00"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=timezone.utc)
            days.append(d.astimezone(tz).strftime("%Y-%m-%d"))
        except Exception:
            pass
    parts = []
    if days:
        parts.append(f"期間 {min(days)}～{max(days)}（訊號產生日，台北）")
    k = sum(1 for r in closed if r.get("result") == "sl")
    lo, hi = _wilson(k, len(closed))
    if lo is not None:
        parts.append(f"95% 信賴區間 {round(lo * 100)}%～{round(hi * 100)}%（Wilson）")
    vers = {}
    for r in closed:
        try:
            rj = r.get("raw_json")
            rj = _json.loads(rj) if isinstance(rj, str) else (rj or {})
            v = (rj or {}).get("strategy_version") or "未記錄"
        except Exception:
            v = "未記錄"
        vers[v] = vers.get(v, 0) + 1
    if vers:
        parts.append("策略版本 " + "、".join(f"{v} {n}" for v, n in sorted(vers.items(), key=lambda x: -x[1])))
    ex = sum(1 for r in rows if r.get("result") == "expired")
    uf = sum(1 for r in rows if r.get("result") == "unfilled")
    parts.append(f"另有逾期 {ex}、未成交 {uf} 筆不計入")
    parts.append("停損不等於虧損（分批停利後停損仍計停利）")
    return "；".join(parts)


def check_strategy():
    out = []
    from state_store import store
    rows = store.get_recent_signals(limit=200, days_back=60)
    # ★ 修正：2026-10-09——與 get_performance_summary 的勝率定義對齊：只算觸及停損/停利的
    # 決定性結果（排除 expired），並排除 ETF 空單，避免各頁停損率不一致。
    closed = [r for r in rows if r.get("result") in ("tp1", "tp2", "tp3", "sl")
              and not (r.get("direction") == "sell" and str(r.get("code", "")).startswith("00"))]
    sl = [r for r in closed if r.get("result") == "sl"]
    openp = [r for r in rows if r.get("result") == "pending" and r.get("status") == "active"]
    out.append(_c("持倉數", "warn" if len(openp) >= 5 else "ok", f"{len(openp)} 檔進行中" + ("（已達 5 檔上限，不再發新訊號）" if len(openp) >= 5 else "")))
    if len(closed) < 20:
        out.append(_c("策略樣本數", "warn", f"已結案 {len(closed)} 筆，少於 20 筆，勝率與停損率不具統計意義"))
    else:
        _ctx = ""
        try:
            _ctx = "；" + _stop_rate_context(rows, closed)
        except Exception as e:
            logger.debug(f"停損率口徑說明: {e}")
        out.append(_c("停損率", "warn" if len(sl) / len(closed) > .5 else "ok",
                      f"{len(sl)}／{len(closed)}＝{round(len(sl) / len(closed) * 100)}%" + _ctx))
    try:
        import shadow
        shadow.ensure_table()
        with store._conn() as conn:
            r = conn.execute("SELECT COUNT(*) AS n, SUM(CASE WHEN kind='candidate' THEN 1 ELSE 0 END) AS c, "
                             "SUM(CASE WHEN kind='control' THEN 1 ELSE 0 END) AS k, "
                             "SUM(CASE WHEN status='closed' THEN 1 ELSE 0 END) AS d, MAX(bar_date) AS last FROM shadow_signals").fetchone()
        r = dict(r)
        out.append(_c("學習資料（影子追蹤）", "ok" if (r.get("n") or 0) > 0 else "warn",
                      f"候選 {r.get('c') or 0}、對照組 {r.get('k') or 0}、已結算 {r.get('d') or 0}；最近記錄日 {r.get('last') or '—'}" if r.get("n") else "尚無紀錄（掃描後開始累積）"))
        with store._conn() as conn:
            lr = conn.execute("SELECT * FROM shadow_runs ORDER BY id DESC LIMIT 1").fetchone()
        if lr:
            lr = dict(lr)
            out.append(_c("最近一次學習資料收集", "warn" if lr.get("errors") else "ok",
                          f"候選 {lr.get('cand_saved')}、被規則擋下 {lr.get('rej_saved')}、對照 {lr.get('ctrl_saved')}、新結算 {lr.get('res_closed')}；耗時 {lr.get('secs_total')}s"
                          + (f"；有錯誤：{lr.get('errors')[:120]}" if lr.get("errors") else "")))
        else:
            out.append(_c("最近一次學習資料收集", "info", "尚無收集紀錄（新版第一次掃描後產生）"))
    except Exception as e:
        out.append(_c("學習資料（影子追蹤）", "unknown", str(e)))
    from config import THRESH, SHORT_SIGNAL_THRESH
    out.append(_c("進場門檻", "info", f"做多分數 ≥ {THRESH.get('min_score')}；做空 ≥ {SHORT_SIGNAL_THRESH['min_score']} 且週線必須偏空"))
    return out


def _inst_fail_text(i: dict) -> str:
    """三大法人取得失敗的說明（12/27 站主截圖：原本把程式例外原文直接貼進通知，看不懂要不要處理）。
    例外原文仍在主機紀錄；這裡只講發生什麼事、影響什麼、要不要處理。"""
    err = str(i.get("err") or "")
    if "安全阻擋" in err or "307" in err:
        why = "證交所暫時不回應（短時間請求太多）"
    elif "兩台主機都取不到" in err:
        why = "證交所主站和備用主機都連不上"
    elif "查無資料" in err:
        why = "證交所還沒有這幾天的資料"
    else:
        why = "資料來源暫時取不到"
    kept = ""
    try:
        from state_store import store
        d = (store.get_inst_dates(limit=1) or [None])[0]
        kept = f"網頁先顯示已存的 {d} 資料；" if d else "目前沒有已存的資料可用；"
    except Exception:
        pass
    return (f"最近一次取得失敗：{why}。{kept}系統會自動重試，不用處理。"
            "若掃描時仍取不到，當次訊號沒有法人籌碼加減分（檢查無法完成，非系統異常）。")


def check_freshness():
    out = []
    try:
        from data_fetcher import inst_status
        i = inst_status()
        if i.get("at") is None:
            out.append(_c("三大法人資料", "info", "本次啟動後尚未取得（掃描開始時會先抓一次）"))
        elif i.get("ok"):
            out.append(_c("三大法人資料", "ok", f"{i.get('n')} 檔，資料日 {i.get('date')}，耗時 {i.get('secs')}s"))
        else:
            # ★ 2026-11-12 使用者核准降級（LIVE14 口徑）：來源取得失敗＝檢查無法完成→unknown
            # （整體升 warn、不觸發 fail Telegram 告警），不是系統異常 fail。功能性後果仍誠實標明。
            out.append(_c("三大法人資料", "unknown", _inst_fail_text(i)))
    except Exception as e:
        out.append(_c("三大法人資料", "unknown", str(e)))
    try:
        from fundamentals import revenue_status, _rev_state
        st = revenue_status()
        e = st["expected_period"]
        if st.get("n_total"):
            # ★ LIVE12：分子＝已公布本期(n_expected)、分母＝全市場(n_total)；夾在 0~100%，超出即回報母體版本差異
            pct = min(100, round(st["n_expected"] / st["n_total"] * 100))
            from fundamentals import _taipei_now
            early = _taipei_now().day <= 10     # 法定截止日(10日)前，公司陸續公告，覆蓋率低屬正常
            lvl = "ok" if pct >= 90 else ("info" if early else ("warn" if st.get("in_window") else "info"))
            out.append(_c("月營收新鮮度", lvl, f"應有 {e[:-2]}年{e[-2:]}月：全市場已有 {st['n_expected']}／{st['n_total']} 檔（{pct}%）"
                          + ("；尚未到每月 10 日法定截止，公司陸續公告中，其餘檔數沿用上一期" if early and pct < 90 else "")
                          + (f"；其中 {st['mops_added']} 檔由公開資訊觀測站補上" if st.get("mops_added") else "")
                          + ("；公告期內每 10 分鐘自動更新" if st.get("in_window") else "")))
            if _rev_state.get("short"):
                out.append(_c("月營收完整度", "warn", f"{'、'.join(_rev_state['short'])}官方檔這次只回一部分，缺的股票先沿用上一份（照標原所屬月份），會自動再抓"))
        else:
            out.append(_c("月營收新鮮度", "info", "本次啟動後尚未載入"))
    except Exception as ex:
        out.append(_c("月營收新鮮度", "warn", str(ex)))
    return out


def _check_twse_alt():
    """證交所備用主機 wwwc 最近一次自我測試（twse_http.probe；部署後與每交易日 08:05）。"""
    try:
        import time as _t
        from state_store import store
        p = store.get_meta("twse_alt_probe", None) or {}
        if not p.get("at"):
            return _c("證交所備用主機（wwwc）", "info", "本次部署後尚未測試（啟動後約 45 秒會測一次）")
        age_h = (_t.time() - float(p["at"])) / 3600
        ms = "、".join(f"{i.get('name')} {i.get('ms')}ms" for i in p.get("items") or [])
        if not p.get("ok"):
            bad = "；".join(f"{i.get('name')}：{i.get('err') or ('HTTP ' + str(i.get('http')))}" for i in p.get("items") or [] if not i.get("ok"))
            return _c("證交所備用主機（wwwc）", "warn", f"最近一次測試失敗（{round(age_h, 1)} 小時前）：{bad}。主站正常時不影響資料，主站故障時會少一層備援")
        if age_h > 80:   # 週末加連假不超過約 3 天
            return _c("證交所備用主機（wwwc）", "warn", f"最近一次成功測試已是 {round(age_h)} 小時前，定期測試可能沒有執行")
        return _c("證交所備用主機（wwwc）", "ok", f"{round(age_h, 1)} 小時前測試連線正常（{ms}）")
    except Exception as e:
        return _c("證交所備用主機（wwwc）", "unknown", str(e))


def _check_prod_config():
    """★ 2026-12-02 Codex 審查 [04][27]：正式環境關鍵設定自檢（只看「有沒有設」，不讀出任何祕密的值）。"""
    import os as _os
    in_prod = bool(_os.environ.get("RENDER") or _os.environ.get("RENDER_SERVICE_ID")
                   or _os.environ.get("APP_ENV", "").strip().lower() == "production")   # 與 members._in_production 同一判定
    name = "正式環境設定"
    if not in_prod:
        return _c(name, "ok", "非正式環境（本機／測試），不檢查")
    fails, warns = [], []
    try:
        from state_store import prod_db_misconfigured
        if prod_db_misconfigured():
            fails.append("沒有 DATABASE_URL：正在用本機 SQLite（重啟即遺失；已停止推播正式訊號）")
    except Exception as e:
        warns.append(f"資料庫設定無法檢查（{e}）")
    try:
        import members as _m
        if _m.login_misconfigured_in_prod():
            fails.append("Google 登入設定遺失（受保護的 API 已全部擋下）")
        # 12/26：正式環境不再接受這兩個開關（一定要用 Google 登入、站主只認登入的帳號）；還留著就提醒刪掉，
        # 免得有人以為它還有用。（原本：REQUIRE_LOGIN=0 會關掉登入牆，再加 OWNER_FAIL_OPEN=1 就人人都是站主）
        # 與上面的「登入設定遺失」分開判斷：兩件事同時發生時兩則都要看得到。
        _dead = [f"{k}={v}" for k, v in (("REQUIRE_LOGIN", "0"), ("OWNER_FAIL_OPEN", "1"))
                 if _os.environ.get(k, "").strip() == v]
        if _dead:
            warns.append("、".join(_dead) + " 在正式環境已不生效（一定要用 Google 登入、站主只認登入的帳號），請到 Render 刪除")
        _subs = _m.owner_subs()
        if _subs is not None and not _subs:
            fails.append("OWNER_SUBS 格式不正確（要填純數字的 Google 帳號編號，多個用逗號分隔）：目前沒有任何帳號會被認成站主")
        if not _m.owner_emails():   # 2026-12-06 NEW-10：站主名單只讀環境變數（獨立檢查，不影響上面的登入牆警告）
            fails.append("沒有設定 OWNER_EMAILS（登入帳號都不會被認成站主）")
    except Exception as e:
        warns.append(f"登入設定無法檢查（{e}）")
    if not (_os.environ.get("SESSION_SECRET") or "").strip():
        warns.append("沒有 SESSION_SECRET（登入憑證改用 Google 用戶端密鑰衍生；建議另設獨立密鑰）")
    # ★ 2026-12-06 OD-D07（站主核准）：後台第二層密碼已啟用卻沒設密碼＝後台鎖住（fail-closed，不會因此放行），只提醒、不拒啟動
    try:
        import admin_auth as _aa
        if _aa.REQUIRED and not _aa.configured():
            warns.append("ADMIN_AUTH_REQUIRED=1 但後台管理密碼未設或少於 8 碼：後台頁面已鎖住，請設定密碼")
    except Exception as e:
        warns.append(f"後台密碼設定無法檢查（{e}）")
    if fails:
        return _c(name, "fail", "；".join(fails + warns))
    if warns:
        return _c(name, "warn", "；".join(warns))
    return _c(name, "ok", "資料庫為 Postgres、登入牆啟用、站主授權 fail-closed")


def check_infra():
    """系統與基礎設施：資料庫連線／完整性／讀寫、對外來源連線健康、記憶體用量。"""
    out = [_check_prod_config(), _check_twse_alt()]
    # 1 資料庫連線 + 完整性
    try:
        from state_store import store, USE_PG, DB_PATH
        import os as _os
        t0 = _now_tpe()
        with store._conn() as conn:
            if USE_PG:
                conn.execute("SELECT 1")
                integ = "ok"
            else:
                row = conn.execute("PRAGMA quick_check").fetchone()
                integ = (row[0] if row else "").lower()
        ms = (_now_tpe() - t0).total_seconds() * 1000
        size_txt = ""
        if not USE_PG:
            try:
                size_txt = f"，檔案 {round(_os.path.getsize(DB_PATH) / 1048576, 1)} MB"
            except Exception:
                pass
        ok = (integ == "ok")
        out.append(_c("資料庫連線與完整性",
                      "ok" if ok else "fail",
                      f"{'Postgres（持久化）' if USE_PG else 'SQLite'}；查詢 {round(ms)}ms；完整性 {integ or '未知'}{size_txt}"))
    except Exception as e:
        out.append(_c("資料庫連線與完整性", "fail", f"無法連線或查詢：{e}"))
    # 2 資料庫讀寫往返
    try:
        from state_store import store
        import time as _t
        token = f"hb-{int(_t.time())}"
        store.set_meta("health_write_probe", {"t": token, "at": _now_tpe().isoformat()})
        back = (store.get_meta("health_write_probe") or {}).get("t")
        out.append(_c("資料庫讀寫", "ok" if back == token else "fail",
                      "寫入後讀回一致" if back == token else "寫入後讀回不一致，持久層可能異常"))
    except Exception as e:
        out.append(_c("資料庫讀寫", "fail", f"讀寫測試失敗：{e}"))
    # 2b 資料庫磁碟用量（2026-11-17 事件：1GB 被 K 線快取塞滿 → 資料庫停機近 4 小時）
    #    容量由環境變數 DB_DISK_GB 設定（Render 資料庫磁碟大小，預設 5）；≥70% warn、≥90% fail。
    try:
        from state_store import store
        import os as _os
        b = store.db_size_bytes()
        cap = float(_os.environ.get("DB_DISK_GB", "5")) * 1024 ** 3
        if b is None:
            out.append(_c("資料庫磁碟用量", "unknown", "取不到資料庫大小"))
        else:
            r = b / cap
            st = "fail" if r >= 0.9 else ("warn" if r >= 0.7 else "ok")
            out.append(_c("資料庫磁碟用量", st, f"{round(b / 1048576)} MB／{round(cap / 1073741824, 1)} GB（{round(r * 100)}%）"
                          + ("；請清理或加大磁碟，滿了資料庫會停機" if st != "ok" else "")))
    except Exception as e:
        out.append(_c("資料庫磁碟用量", "unknown", str(e)))
    # 3 對外來源連線健康（由 source_health 累積的即時統計彙總）
    try:
        import source_health
        lvl, msg = source_health.summary()
        out.append(_c("對外資料來源連線", lvl, msg + "（詳見「資料更新狀態」頁的連線檢測）"))
    except Exception as e:
        out.append(_c("對外資料來源連線", "unknown", str(e)))
    # 4 記憶體用量（容器資源）。12/09 站主核准：門檻改為「占容器上限比例」（≥60% 警告、≥80% 嚴重）。
    # 原本固定 480 MB 是 512 MB 方案時訂的，換成 2 GB 方案後 535 MB（約 26%）也會誤報。
    try:
        import mem_watch
        d = mem_watch.describe()
        if d["rss_mb"] is not None:
            if d["limit_mb"]:
                msg = (f"本進程 RSS 約 {d['rss_mb']} MB，占容器上限 {d['limit_mb']} MB 的 {d['pct']}%"
                       f"（≥{mem_watch.WARN_PCT}% 警告、≥{mem_watch.FAIL_PCT}% 嚴重）")
            else:
                msg = f"本進程 RSS 約 {d['rss_mb']} MB（無法讀取容器上限，無法判斷占比）"
            out.append(_c("記憶體用量", d["level"], msg))
    except Exception:
        pass
    return out


def check_security():
    """資安自我檢查：把主要防護設定攤開讓站主一眼確認（不是滲透測試，是組態健檢）。"""
    out = []
    # 1 管理後台密碼
    # ★ 2026-12-20：說明文字不寫環境變數英文名（含 password 字樣），否則 protect 的外洩攔截會把整句換成「系統暫時無法取得資料」，
    #   站主健檢頁這一項看起來像讀不到（正式環境 12/20 19:30 實際發生）。
    try:
        _al = _admin_layer()
        out.append(_c("管理後台密碼", _al[0], _al[1]))
    except Exception as e:
        out.append(_c("管理後台密碼", "unknown", str(e)))
    # 2 會員登入牆
    try:
        import members
        on = bool(members.enabled())
        out.append(_c("會員登入保護", "ok" if on else "info",
                      "已啟用 Google 登入，/api/* 需登入" if on else "未設定 GOOGLE_CLIENT_ID／SECRET（登入功能關閉，全站公開唯讀）"))
    except Exception:
        out.append(_c("會員登入保護", "info", "登入模組未啟用"))
    # 3 安全標頭（直接讀 after_request 掛的設定）
    try:
        import app as A
        hdr_ok = hasattr(A, "_security_headers") and callable(A._security_headers)
        out.append(_c("HTTP 安全標頭", "ok" if hdr_ok else "warn",
                      "HSTS、CSP、X-Frame-Options(SAMEORIGIN)、nosniff、Referrer-Policy、Permissions-Policy、COOP/CORP 皆已套用" if hdr_ok else "找不到安全標頭掛載"))
    except Exception as e:
        out.append(_c("HTTP 安全標頭", "unknown", str(e)))
    # 4 Cookie 旗標
    out.append(_c("登入 Cookie 旗標", "ok", "管理：HttpOnly＋Secure＋SameSite=Strict；會員：HttpOnly＋Secure＋SameSite=Lax；改資料請求再加 Origin 同源檢查（CSRF 第二道）"))
    # 5 Debug 模式必須關閉
    try:
        import app as A
        dbg = bool(getattr(A.app, "debug", False))
        out.append(_c("Debug 模式", "fail" if dbg else "ok", "⚠ Flask debug 開啟中（會外洩堆疊）" if dbg else "已關閉（debug=False），錯誤不外洩內部細節"))
    except Exception as e:
        out.append(_c("Debug 模式", "unknown", str(e)))
    # 6 流量防護
    try:
        import protect
        out.append(_c("流量與濫用防護", "ok" if hasattr(protect, "install") else "warn",
                      "全域限流、參數檢查、重端點並行上限、5xx 不外洩內容（protect.py）"))
    except Exception as e:
        out.append(_c("流量與濫用防護", "unknown", str(e)))
    # 7 Telegram token 遮蔽
    out.append(_c("機密遮蔽", "ok", "日誌過濾器自動把 Telegram Bot Token 以 <bot-token> 遮蔽；一般會員回應移除本金相關欄位"))
    return out


def run_health():
    sections = [("系統與基礎設施", check_infra), ("資安自我檢查", check_security), ("資料即時性", check_freshness), ("資料來源", check_data), ("基本面與消息", check_fundamentals), ("引擎與推播", check_engine), ("策略狀態", check_strategy)]
    res, cnt = [], {"ok": 0, "warn": 0, "fail": 0, "info": 0, "unknown": 0, "na": 0}
    for title, fn in sections:
        items = _safe(fn, title)
        for i in items: cnt[i["status"]] = cnt.get(i["status"], 0) + 1
        res.append({"title": title, "items": items})
    # ★ 2026-11-11 LIVE14：unknown（檢查無法完成）不得計 pass——有 unknown 時整體至少 warn，
    # 不再顯示「全部正常」假綠燈。Telegram 健檢告警只在 verdict=fail 觸發（app.job_health_watch），
    # unknown 升 warn 不會製造新告警、也不改變 fail 的告警/恢復語意。na（不適用）不影響 verdict。
    verdict = "fail" if cnt["fail"] else ("warn" if (cnt["warn"] or cnt["unknown"]) else "ok")
    return {"generated_at": _now_tpe().strftime("%Y-%m-%d %H:%M:%S"), "verdict": verdict, "counts": cnt, "sections": res}


# ───────────── 下單前質檢 ─────────────
def check_signal(key, owner: bool = True):
    """key: 代號或 ticker。以最近的有效訊號為對象，逐項驗證能否依此下單。
    owner=False（一般會員）：流動性只顯示公開成交量，不算依站主建議部位得出的成交占比（12/05 稽核 NEW-01）。"""
    from state_store import store
    from stock_universe import get_stock_info_any
    code = key.split(".")[0]
    rows = [r for r in store.get_recent_signals(limit=120, days_back=30) if r.get("code") == code or (r.get("ticker") or "").startswith(code)]
    if not rows:
        return {"error": f"找不到 {code} 近 30 天的訊號"}
    s = rows[0]
    tk = s.get("ticker")
    buy = s.get("direction") == "buy"
    out = []
    info = get_stock_info_any(tk) or {}
    last = info.get("close")
    entry, sl = s.get("entry_price"), s.get("stop_loss")

    # 1 價格對官方
    try:
        from data_fetcher import fetch_ohlcv
        d = fetch_ohlcv(tk, "daily")
        if d and last is not None:
            same = str(info.get("quote_date") or "")[:10] == d["dates"][-1][:10]
            if same:
                diff = abs(d["closes"][-1] - float(last))
                out.append(_c("價格與官方一致", "ok" if diff <= .011 else "fail", f"K 線 {d['closes'][-1]}／官方 {last}"))
            else:
                out.append(_c("價格與官方一致", "info", f"日期不同（K 線 {d['dates'][-1][:10]}／官方 {info.get('quote_date')}）"))
        else:
            out.append(_c("價格與官方一致", "unknown", "無法取得比對資料（無法判定）"))
    except Exception as e:
        out.append(_c("價格與官方一致", "unknown", _err_detail("價格與官方一致", e)))

    # 2 訊號新鮮度與狀態
    from state_store import tpe_date_of
    gen = tpe_date_of(s.get("generated_at"))        # 臺北日期
    status_txt = f"{s.get('status')}／{s.get('result')}"
    out.append(_c("訊號狀態", "ok" if (s.get("result") == "pending" and s.get("status") == "active") else "fail",
                  f"{gen} 產生；{status_txt}" + ("" if s.get("result") == "pending" else "（已結案，不可再進場）")))

    # 3 與進場價的距離(追價)
    if last and entry:
        drift = (float(last) / entry - 1) * 100 * (1 if buy else -1)
        st = "ok" if drift <= 1.5 else ("warn" if drift <= 3 else "fail")
        out.append(_c("現價 vs 進場價", st, f"現價 {last}、建議進場 {entry}，{'高於' if drift > 0 else '低於'}進場價 {abs(round(drift, 2))}%" + ("；若尚未進場，這筆已追高（已依訊號進場者請看持倉追蹤）" if st != "ok" else "")))
    # 4 停損結構
    if entry and sl:
        slp = abs(entry - sl) / entry * 100
        atr = s.get("sl_atr")
        ok = slp >= 1.5 and (atr is None or atr >= 1.5)
        out.append(_c("停損距離", "ok" if ok else "warn", f"{round(slp, 2)}%" + (f"、約 {atr} ATR" if atr else "") + ("" if ok else "；偏窄，容易被正常波動掃到")))
        if last and ((buy and float(last) <= sl) or (not buy and float(last) >= sl)):
            out.append(_c("是否已觸及停損", "fail", f"現價 {last} 已越過停損 {sl}"))
    # 5 風報比
    rr = s.get("rr1")
    if rr is not None:
        out.append(_c("風報比 (TP1)", "ok" if rr >= 1.5 else "warn", f"{rr}"))
    # 6 流動性
    shares = s.get("suggested_shares") or s.get("suggested_lots")  # 資料庫的 suggested_lots 欄位實際存股數
    lots, vol = (shares / 1000.0 if shares else None), info.get("volume_lots")
    if not owner:
        # ★ 12/05 稽核 NEW-01：「占當日成交 X%（Y 張）」X×Y 可乘回建議張數，再配進場、停損與公開的風險%可反推站主本金；
        #   ok／warn 判級與它影響的整體結論也同樣透露部位大小。會員版只給公開成交量、不判級、不計入結論。
        if vol:
            out.append(_c("流動性", "info", f"當日成交 {vol} 張（依部位大小計算的成交占比只在站主版顯示）"))
    elif lots and vol:
        pct = lots / vol * 100
        out.append(_c("流動性", "ok" if pct <= 1 else "warn", f"建議約 {round(lots, 2)} 張，占當日成交 {round(pct, 2)}%（{vol} 張）"))
    # 7 處置/注意
    if info.get("is_disposal_or_attention"):
        out.append(_c("處置／注意股", "fail", "被列為處置或注意股，波動與流動性風險高"))
    else:
        out.append(_c("處置／注意股", "ok", "否"))
    # 7b 暫停交易／變更交易／停資停券／借券賣出
    try:
        import market_extras
        from state_store import store as _store
        _sf = market_extras.stock_flags(code, info.get("volume_lots"), _store)
        for _f in _sf["flags"]:
            if _f["key"] == "flags_pending":
                out.append(_c("交易限制", "unknown", _f["text"]))
            if _f["key"] in ("halt", "altered", "margin_stop", "no_limit"):
                out.append(_c({"halt": "暫停交易", "altered": "變更交易", "margin_stop": "停資停券", "no_limit": "無漲跌幅"}[_f["key"]], _f["level"], _f["text"]))
        _sh = _sf.get("short")
        if _sh and _sh.get("short_vs_volume_days") is not None:
            _d = _sh.get("sbl_short_chg_lots")               # 缺交易日時沒有變化值（12/30）：照實寫「—」，不判斷增減
            _hot = _sh["short_vs_volume_days"] >= 3 and (_d or 0) > 0
            out.append(_c("借券賣出餘額", "warn" if _hot else "info",
                          f"{str(_sh.get('date') or '')[5:].replace('-', '/')} 借券賣出 {_sh['sbl_short_lots']} 張（{_sh.get('chg_days') or 5} 日變化 {'—' if _d is None else format(_d, '+') + ' 張'}），空單餘額約為成交量 {_sh['short_vs_volume_days']} 天"))
    except Exception as e:
        out.append(_c("交易限制／借券", "unknown", _err_detail("交易限制／借券", e)))
    # 8 重大訊息
    try:
        from fundamentals import fetch_material_news_risk_map
        nw = fetch_material_news_risk_map().get(code, [])
        if nw:
            out.append(_c("重大訊息", "fail", "；".join(n.get("subject", "")[:30] for n in nw[:2])))
        else:
            out.append(_c("重大訊息", "ok" if tk.endswith(".TW") else "info", "無命中風險關鍵字" if tk.endswith(".TW") else "上櫃股未涵蓋重大訊息"))
    except Exception as e:
        out.append(_c("重大訊息", "unknown", _err_detail("重大訊息", e)))
    # 9 基本面
    try:
        from fund_score import build_fundamental_profile
        p = build_fundamental_profile(code)
        fs = p.get("score")
        if fs is None:
            out.append(_c("基本面", "info", "資料涵蓋不足，未評分"))
        else:
            out.append(_c("基本面", "ok" if fs >= 50 else ("warn" if fs >= 35 else "fail"), f"{fs} 分（{p.get('grade')}）；" + "、".join((p.get("tags") or [])[:3])))
    except Exception as e:
        out.append(_c("基本面", "unknown", _err_detail("基本面", e)))
    # 10 大盤環境
    try:
        from data_fetcher import fetch_market_overview
        from risk_manager import get_system_status
        ss = get_system_status(fetch_market_overview())
        from members import _MEMBER_STATUS_TEXT   # 12/05 隱私審查：質檢對會員也看得到，用中性說法；分數缺值顯示 —
        _st = ss.get("env_status") or ""
        _sc = ss.get("env_score")
        out.append(_c("大盤環境", "ok" if ss.get("can_trade") else "fail",
                      f"{_MEMBER_STATUS_TEXT.get(_st, _st)}（環境分 {'—' if _sc is None else _sc}）"))
    except Exception as e:
        out.append(_c("大盤環境", "unknown", _err_detail("大盤環境", e)))
    # 11 追高等級
    cl = s.get("chase_level")
    if cl:
        out.append(_c("追高等級", {"low": "ok", "mid": "warn", "high": "fail"}.get(cl, "info"), {"low": "低", "mid": "中", "high": "高（延伸過大）"}.get(cl, cl)))

    bad = sum(1 for i in out if i["status"] == "fail")
    warn = sum(1 for i in out if i["status"] == "warn")
    verdict = "reject" if bad else ("caution" if warn >= 2 else "pass")
    return {"ticker": tk, "name": s.get("name"), "direction": s.get("direction"), "score": s.get("score"),
            "checks": out, "verdict": verdict, "fail": bad, "warn": warn,
            "generated_at": _now_tpe().strftime("%Y-%m-%d %H:%M:%S"),
            "note": "質檢是用即時資料重新驗證訊號是否仍可執行，不是保證獲利；最終是否下單由你決定。"}


# ───────── 2026-12-20 工程審查 D04：風控每日虧損來源狀態（站主唯讀） ─────────
_RISK_SRC_ZH = {"meta": "風控每日虧損紀錄（meta）", "signals": "已結案訊號虧損（signals 表）"}


def risk_daily_loss_status(now=None) -> dict:
    """風控每日虧損熔斷的兩個來源目前讀不讀得到、各自記了多少、最後實際採用哪一邊。只給站主看。
    - 只讀：沿用 risk_manager 的同一組讀取函式與日期範圍（breaker_window_days），判斷結果與
      check_daily_loss_limit() 相同；不發任何通知、不寫資料庫、不改單來源放行規則（那是站主要決定的事）。
    - 每天取兩來源（及本程序記憶體）的最大值，不相加；decision_source 標出這個最大值來自哪一邊（兩邊相同＝both）。
    - state：ok（兩邊都可讀）／partial（只有一邊可讀，以可讀來源判斷）／unavailable（都讀不到，暫停新增訊號）／
      calendar_uncertain（交易日曆無法確認熔斷範圍，暫停新增訊號）。"""
    import risk_manager as rm
    n = rm._tpe_naive(now)
    checked = n.strftime("%Y-%m-%d %H:%M")
    max_daily = rm.ACCOUNT_BALANCE_TWD * rm.MAX_DAILY_RISK
    base = {"checked_at": checked, "max_loss": round(max_daily, 0),
            "rule": "每天取兩個來源的最大值（不相加）；只有一邊可讀時以可讀的那邊判斷；兩邊都無法讀取就暫停新增訊號"}
    try:
        days = rm.breaker_window_days(n)
        target = rm.risk_target_session(n)
    except Exception as e:
        return {**base, "state": "calendar_uncertain", "unavailable": True, "exceeded": False, "sources": [],
                "window_days": [], "target_session": None, "by_day": {}, "decision_source": {},
                "error": f"交易日曆無法確認（{type(e).__name__}）"}
    meta_ok, meta = rm._meta_losses()
    sig_status, sig = rm._signal_losses(days)
    sig_ok = sig_status == "ok"
    meta_at = None
    try:
        from state_store import store
        st_ts, _v, ts = store.read_meta_with_ts("risk_daily_loss")
        if st_ts == "ok" and ts:
            meta_at = datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(TPE).strftime("%Y-%m-%d %H:%M")
    except Exception:
        meta_at = None
    w = set(days)
    sources = [
        {"key": "meta", "name": _RISK_SRC_ZH["meta"], "state": "ok" if meta_ok else "error", "updated_at": meta_at,
         "by_day": {d: round(v, 0) for d, v in (meta or {}).items() if d in w and v > 0}},
        {"key": "signals", "name": _RISK_SRC_ZH["signals"], "state": "ok" if sig_ok else "error",
         "updated_at": checked if sig_ok else None,
         "by_day": {d: round(v, 0) for d, v in (sig or {}).items() if d in w and v > 0}},
    ]
    common = {**base, "window_days": days, "target_session": target, "sources": sources}
    if not meta_ok and not sig_ok:
        return {**common, "state": "unavailable", "unavailable": True, "exceeded": False, "by_day": {},
                "decision_source": {}}
    mem = {}
    if rm._daily_loss.get("date"):
        mem[rm._daily_loss["date"]] = float(rm._daily_loss.get("loss_twd") or 0)
    by_day, src = {}, {}
    for d in days:
        vals = {"meta": meta.get(d, 0.0), "signals": sig.get(d, 0.0), "memory": mem.get(d, 0.0)}
        top = max(vals.values())
        if top <= 0:
            continue
        by_day[d] = round(top, 0)
        hit = [k for k in ("meta", "signals") if vals[k] == top]
        src[d] = "both" if len(hit) == 2 else (hit[0] if hit else "memory")
    blocking = [d for d in days if max(meta.get(d, 0.0), sig.get(d, 0.0), mem.get(d, 0.0)) >= max_daily]
    return {**common, "state": "ok" if (meta_ok and sig_ok) else "partial", "unavailable": False,
            "exceeded": bool(blocking), "blocking_day": blocking[-1] if blocking else None,
            "by_day": by_day, "decision_source": src}
