"""抓取模組（2026-12-25，站主要求：每支爬蟲都要有備援、會自己學習、站主監控得到、不吃記憶體）。

設計見 docs/design/CRAWLER_DESIGN_1225.md。這一版（第 1 階段）只做「看得見＋學得到」：
  registry  每項資料的來源順序、故障域、公布時間（寫在程式裡，改動走 PR）
  ledger    每項資料×來源最近的結果、處理中的抓取、學習紀錄（記憶體 ring buffer，幾 KB）
  planner   依成績算來源排名建議、依實際拿到資料的時間學公布時間（影子模式：只建議、不改正式抓取順序）
  monitor   給站主看的總表（/api/admin/crawler，系統工具頁「資料抓取監控」）
原則：不造假、不繞過站方存取管制、正式環境不自己改程式（只產生建議與診斷包，由人核准後以 PR 部署）。
本套件不 import 策略程式（scanner／signal_engine／risk_manager／strategy_version）。
"""
from .ledger import note, track, event, diagnose   # noqa: F401
