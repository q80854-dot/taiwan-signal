# 新量化（挑戰者策略）接入介面（2026-12-02）

> **使用者決定（2026-12-02）**：停損率 87% 的處理「先回測再決定」；同時「現在就開始準備新量化接入介面」，讓新量化完成後可以直接接上驗證。
> **實作狀態**：第一階段已實作（`challenger.py`、`app.py` 三個路由、`tests/test_challenger_1202.py`）。預設關閉，設定上傳金鑰後才啟用。
> **不影響**：現有訊號、風控、推播、`config_hash`（只記錄、不推播）。

## 〇、做法：接入，不是合併

現有系統分兩層：

| 層 | 內容 | 新量化接上後 |
|---|---|---|
| 平台層 | 資料抓取與多重備援（證交所主站／備用主機 wwwc／OpenAPI／FinMind）、5 次掃描、08:20 綜合定案、風控上限、影子紀錄、Telegram、每小時健檢 | **保留** |
| 策略層 | 選股與打分（`signal_engine.generate_signal_tw`） | 新量化先以「挑戰者」並行，驗收通過才替換 |

流程：**上傳候選 → 與現有策略同口徑結算 → 同一批訊號日比較 → 事先登記的驗收標準 → 使用者核准 → 正式替換（改 `config_hash`，記 DECISION_LOG）**。

## 一、第一階段：每日檔案上傳（已實作）

新量化在你的電腦上用完整歷史資料運算，每個交易日收盤後把「隔天要進場的候選清單」上傳到平台。

### 1. 開通
在 Render 設定環境變數 `CHALLENGER_UPLOAD_TOKEN`（至少 24 個字元的亂數；可用 `python -c "import secrets;print(secrets.token_urlsafe(32))"` 產生）。未設定時上傳網址回 403（功能未啟用）。

### 2. 上傳
`POST https://taiwan-signal.onrender.com/api/public/challenger/upload`
標頭：`Authorization: Bearer <CHALLENGER_UPLOAD_TOKEN>`、`Content-Type: application/json`

```json
{
  "strategy": "quant-v1",
  "model_version": "2026.12.02-a",
  "asof_bar_date": "2026-12-01",
  "candidates": [
    {"ticker": "2330.TW", "direction": "buy", "entry": 2280, "stop": 2200,
     "tp1": 2400, "tp2": 2480, "tp3": 2560, "score": 0.71,
     "reason": "20 日動能＋外資連買", "features": {"mom20": 0.12}},
    {"ticker": "6488.TWO", "direction": "sell", "entry": 400, "stop": 420, "tp1": 380}
  ]
}
```

| 欄位 | 必填 | 說明 |
|---|---|---|
| `strategy` | ✓ | 策略名稱：2～40 字小寫英數、底線或連字號 |
| `model_version` | ✓ | 模型版本（追溯用，最多 64 字） |
| `asof_bar_date` | ✓ | 這份候選是用「哪一天收盤」的資料算出來的；**必須等於平台最新官方交易日**，過期或未來整批拒收 |
| `ticker` | ✓ | `2330.TW`（上市）／`6488.TWO`（上櫃） |
| `direction` | ✓ | `buy` 或 `sell` |
| `entry`、`stop` | ✓ | 規劃進場價與停損；停損須在正確的一邊，距離至少 0.5% |
| `tp1`～`tp3` | | 停利（分批出場，與正式推播相同）；給了就必須在正確的一邊 |
| `score` | | 排序用分數（任意尺度） |
| `reason`、`features` | | 原因文字（300 字內）、特徵（JSON，4,000 字內），供事後分析 |

回應：`{"ok": true, "accepted": 2, "duplicate": 0, "rejected": [{"index": 3, "ticker": "...", "reason": "..."}]}`。整批問題回 422 並寫明原因。

範例程式：`research/challenger_upload_example.py`（從環境變數讀金鑰，不寫進程式）。

### 3. 驗證規則（寧可不收，也不收錯）
- 日期不是平台最新交易日 → 整批拒收（不把舊資料當今天）。
- 每一筆：代號格式、方向、停損／停利位置、停損距離、進場價與官方收盤相差 > 15%（疑似資料錯誤）→ 該筆拒收並回傳原因。
- 同一策略、同一天、同一檔只收第一次上傳（**不允許事後改答案**）。
- 一次最多 200 筆、256KB。

### 4. 結算（與現有策略完全同一套）
每天影子結算時一併結算挑戰者候選，直接呼叫影子資料的同一組函式：
- `shadow._load_bars`（平台日 K）、`shadow._rescale`（除權息還原）；
- `shadow._entry_unfillable`（隔日一價鎖死、買不到 → `unfilled`，不計入）；
- `shadow._champion_track`（隔日開盤成交、TP1/TP2/TP3 各 1/3、移動停損、到期、滑價＋手續費＋證交稅＋借券費 → 淨 R）。

平台沒有日 K 的標的（不在掃描母體）過期後標 `unresolved`，不計入。

### 5. 查看與匯出（站主）
- `GET /api/admin/challenger`：每個策略的筆數、已定案、平均淨 R（以訊號日為叢集的拔靴 95% 信賴區間）、**同一批訊號日**與現有策略的平均淨 R 對照、驗收門檻進度。
- `GET /api/admin/challenger/export.csv?strategy=quant-v1`：逐筆明細。

## 二、驗收標準（事先登記，看結果前就定好）

與 `docs/research/DAILY_SELECTION_STUDY_1129.md` 第五節同一套程序：
1. 至少 **60 個交易日**、**300 筆**已定案候選（`promotion_gate.ready`）。
2. 每筆平均淨 R 的 95% 信賴下界 **> 0**，且在同一批訊號日 **高於現有策略**。
3. 帳戶層模擬（`research/portfolio_options_1202.py` 同一套規則：每筆 2%、最多 5 檔、未平倉風險 ≤ 6%）的報酬／最大回撤優於現有策略。
4. 使用者核准 → 改 `config_hash`、記 DECISION_LOG → 正式替換。

## 三、第二階段（之後）：程式模組直接接入
驗收通過後，把新量化改寫成平台內的模組：`generate_candidates(asof_bar_date, universe, data) -> List[dict]`（輸出格式與上表相同），由 08:20 綜合定案直接呼叫，沿用平台的資料、風控與推播。第一階段的上傳格式就是第二階段的輸出格式，不需要改兩次。

## 四、資料口徑一致性
新量化用 FinMind 歷史資料研究、平台用證交所即時資料。2026-12-01 已逐檔驗證兩者三大法人一致（T86 與 FinMind 1,354／1,354 檔完全相同，見 DECISION_LOG OPS-1201-TWSE-WWW-3）。價格以證交所官方收盤為準，上傳時會比對。
