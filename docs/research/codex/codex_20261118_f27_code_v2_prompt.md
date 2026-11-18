# 請 Codex 審查：F27 階段 0 探測程式（第 2 輪）

你是本專案的審查者。請只讀本機檔案（唯讀、不連網、不修改檔案、不跑會寫檔或連線的程式）。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 6 版）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試替身子程序：research/pipeline/tests/f27_testchild.py（只在測試使用）
- 測試：research/pipeline/tests/f27_probe_check.py（67 項全過；本機假伺服器，明文與以 openssl 臨時產生之測試 CA 的 TLS）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v1_answer.md

## 第 1 輪意見的處理

| # | 意見 | 處理 |
|---|---|---|
| 1 | 重試可在核准消耗／逾期後送出；7 日界線 | 核准改在 `get()` 結束（含重試）後才以 stage_done 消耗；`_gate()` 每次嘗試（含重試）在鎖內重新確認未結案、停止紀錄、核准、帳本、額度；節流等待後、放行前再呼叫 `load_approval()`，失效則不放行（保留以 not_released 結案）；效期改為 `> timedelta(days=7)`。測試：末筆資料額度以 5xx 結束 → 重試照送、成功後才 stage_done；節流中逾期 → 0 個請求；7 日＋1 小時拒送。 |
| 2 | 換 TS_DATA 可重置額度與未結案；exists 失敗開放；帳本一致性 | 帳本與全域未結案移到固定目錄（%LOCALAPPDATA%/taiwan-signal/_guard/f27）；核准紀錄加 `data_root` 並核對；`exists_strict()`：非「不存在」的 OSError → Unknown → 停送；帳本核對 total＝分項和＝明細數、各分項＝明細計數、不超上限。測試：換資料根目錄拒送且額度不重置。 |
| 3 | 標頭與退出競態；阻擋頁漏判 | `_monitor()` 每輪先判期限、退出後補讀標頭並套停送；阻擋頁檢查改為任何狀態碼、含部分本文；一般標記出現在 `<title>` 也判。測試：403／429 快速回應、站外 3xx、部分本文含 `/cdn-cgi/challenge`。 |
| 4 | 子程序可被 job.json 改主機／測試設定 | 正式子程序固定 https、www.twse.com.tw、443、CERT_REQUIRED＋主機名驗證，不讀 job.json 的主機、埠或測試設定，並自驗路徑；測試替身移到 tests/f27_testchild.py（以解析對映到 127.0.0.1、測試 CA，仍走正式 `make_ctx`）；正式入口拒絕測試設定或替身子程序（以 `main(config_factory=…)` 實際驗證）。類別 page／data 由操作者依網址指定，範圍控制由逐一人工選網址負責（寫在程式說明）。 |
| 5 | 節流、期限、Job handle、失敗路徑、pid 查詢、總額用罄 | 節流以帳本的上次放行時間（牆鐘）計，在保留寫入之後、放行之前等待；監看每輪先判期限；`Job.close()` 於 `get()` 的 finally；核准無法解析、帳本或未結案無法確認、保留寫入失敗、Job 加入失敗都寫停止紀錄；`pid_alive()` 查詢失敗回 None（未知，未結案一律封存）；總額用罄寫 `quota_exhausted` 停止紀錄。 |
| 6 | 本文完整性、讀取量、TLS 擷取時點、存證 | 有 Content-Length 時核對讀足（short_read＝失敗）；每次讀取量 ≤ 上限＋1；TLS 資訊在 `connect()` 後、送出請求前寫 tls.json；gzip 先寫暫存再改名；輸出資料夾 `probe_<首次嘗試 UTC>`；紀錄分列保留時間與放行時間。 |
| 測試 | 期限只查第一次、容許 0.3 秒；跨 ID 手寫；入口只查字串；無 TLS | 期限三情形改為兩次嘗試都 ≤ 期限且子程序已不存在；拒送與停送案例都核對伺服器收到 0 個請求；停止紀錄兩處分別寫入失敗（注入）→ in_flight 保留 → 下次封存；TLS 正例、未受信任 CA、主機名不符；正式入口以 `main()` 實測。跨 ID 案例仍以預置 inflight.json 模擬他核准崩潰遺留（崩潰的真實情境另有第 16 項）。 |

請判定：1. 第 1 輪各點是否已處理；2. 有無會讓請求超出額度、未停送或繞過白名單的路徑；3. 測試是否足以驗收。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
