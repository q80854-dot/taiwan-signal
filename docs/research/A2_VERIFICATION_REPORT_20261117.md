# A2 歷史證券母檔 驗證報告（build `20261117T104356Z_7edd`）

> 依設計第 6 版第 8 節產出。程式 commit：`cddb1728f5f8b126ba6526dcf5cc2e1989a0e9dd`（報告產生時工作區另含本報告程式）。只讀建置結果與原始資料；數字皆由程式計算。
> 本報告不構成訊號、建立訓練資料、模型訓練或回測的許可。

## 1. 行情解析
| 市場 | 狀態 | 日數 |
|---|---|---|
| tpex | ok | 4633 |
| twse | ok | 4632 |

每年每日收錄列數（最小／中位／最大）：
| 市場 | 年 | 最小 | 中位 | 最大 |
|---|---|---|---|---|
| tpex | 2008 | 762 | 942 | 1109 |
| tpex | 2009 | 717 | 796 | 1260 |
| tpex | 2010 | 559 | 1256 | 1517 |
| tpex | 2011 | 563 | 586 | 606 |
| tpex | 2012 | 605 | 622 | 637 |
| tpex | 2013 | 635 | 643 | 658 |
| tpex | 2014 | 657 | 666 | 684 |
| tpex | 2015 | 684 | 695 | 708 |
| tpex | 2016 | 707 | 720 | 729 |
| tpex | 2017 | 730 | 741 | 751 |
| tpex | 2018 | 752 | 776 | 802 |
| tpex | 2019 | 800 | 854 | 878 |
| tpex | 2020 | 876 | 882 | 892 |
| tpex | 2021 | 890 | 899 | 904 |
| tpex | 2022 | 896 | 904 | 910 |
| tpex | 2023 | 903 | 908 | 912 |
| tpex | 2024 | 910 | 922 | 944 |
| tpex | 2025 | 942 | 965 | 988 |
| tpex | 2026 | 987 | 1009 | 1022 |
| twse | 2008 | 716 | 733 | 742 |
| twse | 2009 | 741 | 753 | 780 |
| twse | 2010 | 776 | 783 | 808 |
| twse | 2011 | 808 | 821 | 853 |
| twse | 2012 | 853 | 860 | 871 |
| twse | 2013 | 868 | 873 | 897 |
| twse | 2014 | 896 | 901 | 911 |
| twse | 2015 | 909 | 922 | 941 |
| twse | 2016 | 938 | 954 | 983 |
| twse | 2017 | 982 | 1008 | 1037 |
| twse | 2018 | 1037 | 1058 | 1073 |
| twse | 2019 | 1075 | 1098 | 1116 |
| twse | 2020 | 1111 | 1117 | 1124 |
| twse | 2021 | 1120 | 1133 | 1151 |
| twse | 2022 | 1150 | 1168 | 1181 |
| twse | 2023 | 1178 | 1198 | 1222 |
| twse | 2024 | 1221 | 1248 | 1275 |
| twse | 2025 | 1274 | 1297 | 1333 |
| twse | 2026 | 1332 | 1366 | 1390 |

## 2. 官方停牌事件日（halt_event_on_date）的收錄與成交量三態
用來回答「行情表是否收錄停牌證券」。in_table 1＝當日官方表有此代號。
| 市場 | in_table | 成交量 | 日數 |
|---|---|---|---|
| tpex | 0 | n/a | 1 |
| tpex | 1 | volume_positive | 214 |
| tpex | 1 | volume_zero | 259 |
| twse | 1 | volume_positive | 268 |
| twse | 1 | volume_zero | 435 |

## 3. 觀測區段、代號格式與跨市場
| 市場 | 代號樣式（只是描述，不是資格） | 區段數 |
|---|---|---|
| tpex | 4碼數字 | 1100 |
| tpex | 含英文 | 146 |
| tpex | 數字 | 2825 |
| twse | 4碼數字 | 1227 |
| twse | 含英文 | 162 |
| twse | 數字 | 201 |

| 市場 | left_censored | right_censored | 區段數 |
|---|---|---|---|
| tpex | False | False | 2354 |
| tpex | False | True | 608 |
| tpex | True | False | 695 |
| tpex | True | True | 414 |
| twse | False | False | 117 |
| twse | False | True | 756 |
| twse | True | False | 84 |
| twse | True | True | 633 |

同日同代號兩市場收錄：0 個（代號×日），代號數 0；例：[]

身分待查候選：{'long_absence_alert': 157, 'name_change': 277}

## 4. 終止事件與觀測邊界
| 櫃買官方終止（S4）與 last_seen 的關係 | 筆數 |
|---|---|
| 無區段（多為 2008 年前終止或非行情表證券） | 272 |
| 終止日 ≤ last_seen（終止後仍被收錄，見衝突） | 5 |
| 終止日在 last_seen 後 1–7 曆日 | 131 |
| 超過 31 曆日 | 30 |
| 8–31 曆日 | 41 |

終止日 ≤ last_seen 例（代號、終止日、first_seen、last_seen）：[('4801', '2007-10-24', '2008-01-02', '2013-04-29'), ('5207', '2007-05-29', '2008-01-02', '2009-02-02'), ('5204', '2008-04-29', '2008-04-29', '2011-08-04'), ('5414', '2008-01-01', '2008-01-02', '2008-04-25'), ('5318', '2009-09-08', '2008-01-02', '2012-11-05')]

終止後仍被收錄（TERMINATION_CONFLICT）：3214 個代號×日，代號數 5；前 10 名：[(('tpex', '4801'), 1299), (('tpex', '5204'), 806), (('tpex', '5318'), 780), (('tpex', '5207'), 254), (('tpex', '5414'), 75)]

供應商終止（S5）連結結果：{'after_last_seen|market_inferred': 275, 'in_segment|market_inferred': 28, 'link_conflict': 413, 'before_first_seen|market_inferred': 10}

轉板候選：84；其中有中間交易日（產生 TRANSFER_UNCONFIRMED 排除）：1

## 5. 停牌事件：官方配對結果與 2023 證交所 vs FinMind
| 市場 | 配對方式 | 筆數 |
|---|---|---|
| tpex | paired_rows | 2712 |
| tpex | resume_row_without_start | 28 |
| tpex | same_row | 26 |
| tpex | start_row | 43 |
| twse | same_row | 7225 |
| twse | start_row | 35 |

| 市場 | 連結結果 | 筆數 |
|---|---|---|
| tpex | before_first_seen | 1 |
| tpex | in_segment | 237 |
| tpex | no_segment | 2543 |
| tpex | unparsable_halt | 28 |
| twse | in_segment | 262 |
| twse | no_segment | 6998 |

2023：證交所官方事件（代號, 起日）7 筆；FinMind 全部 254 筆，其中代號只在證交所行情表出現者 8 筆（去重後）。
FinMind 有、官方無（只在證交所出現的代號）：1 筆，例 [('6885', '2023-12-21')]；官方有、FinMind 無：0 筆，例 []
判讀：若「FinMind 有、官方無」的事件屬於證交所行情表收錄的代號，則官方 2023 檔可能不完整；本報告只列差集，不據此升降涵蓋等級。

## 6. 停牌涵蓋矩陣（初始化結果，尚無任何年度升為 available）
| 市場 | 年 | 涵蓋 |
|---|---|---|
| tpex | 2008 | zero_rows_unverified |
| tpex | 2009 | zero_rows_unverified |
| tpex | 2010 | zero_rows_unverified |
| tpex | 2011 | partial_or_unverified |
| tpex | 2012 | partial_or_unverified |
| tpex | 2013 | partial_or_unverified |
| tpex | 2014 | partial_or_unverified |
| tpex | 2015 | partial_or_unverified |
| tpex | 2016 | partial_or_unverified |
| tpex | 2017 | partial_or_unverified |
| tpex | 2018 | partial_or_unverified |
| tpex | 2019 | partial_or_unverified |
| tpex | 2020 | partial_or_unverified |
| tpex | 2021 | partial_or_unverified |
| tpex | 2022 | partial_or_unverified |
| tpex | 2023 | partial_or_unverified |
| tpex | 2024 | partial_or_unverified |
| tpex | 2025 | partial_or_unverified |
| tpex | 2026 | partial_or_unverified |
| twse | 2008 | none |
| twse | 2009 | none |
| twse | 2010 | none |
| twse | 2011 | partial_or_unverified |
| twse | 2012 | partial_or_unverified |
| twse | 2013 | partial_or_unverified |
| twse | 2014 | partial_or_unverified |
| twse | 2015 | partial_or_unverified |
| twse | 2016 | partial_or_unverified |
| twse | 2017 | partial_or_unverified |
| twse | 2018 | partial_or_unverified |
| twse | 2019 | partial_or_unverified |
| twse | 2020 | partial_or_unverified |
| twse | 2021 | partial_or_unverified |
| twse | 2022 | partial_or_unverified |
| twse | 2023 | partial_or_unverified |
| twse | 2024 | partial_or_unverified |
| twse | 2025 | partial_or_unverified |
| twse | 2026 | partial_or_unverified |

## 7. 排除清單統計
| reason_code | 筆數 |
|---|---|
| EMERGING_NO_HISTORY | 1 |
| EVENT_LINK_UNRESOLVED | 29503 |
| HALT_COVERAGE_UNKNOWN | 38 |
| HALT_END_UNKNOWN | 30 |
| TERMINATION_CONFLICT | 3214 |
| TERMINATION_UNCONFIRMED | 3048 |
| TRANSFER_UNCONFIRMED | 1 |
| TYPE_UNKNOWN_ON_DATE | 5661 |

| EVENT_LINK_UNRESOLVED 市場 | 等級 | 原因 | 筆數 |
|---|---|---|---|
| twse | VENDOR | link_conflict | 9967 |
| tpex | VENDOR | link_conflict | 9967 |
| twse | OFFICIAL | no_segment | 6998 |
| tpex | OFFICIAL | no_segment | 2543 |
| tpex | OFFICIAL | unparsable_halt | 28 |

daily_view 共 21,351,778 列；`possible_trade_day`＝0（因所有年度停牌涵蓋未驗證、且無任何交易日有類別證據）。

**已驗證普通股交易日子集：空集合。** 類別證據只有 ISIN 擷取日 ['2026-11-14']，該日不是任何市場的觀測交易日。不宣稱已建立歷史普通股母體，排除統計也不代表倖存者偏差已消除。

## 8. A1 與 F11
6488 相關日：[('2015-09-25', 'tpex', '1', 'volume_positive', 'coverage_unknown')]
6488 觀測區段：[('tpex:6488:obs1', '2015-09-25', '2026-11-16')]
F11 兩異常日（2015-04-10、04-22）在櫃買觀測區段 first_seen 之前；證交所也無此代號區段。市場身分仍無官方歷史證據（興櫃無歷史），維持不可用，成因未證實。

## 8b. 櫃買每日收錄列數 2008–2010 偏高的組成
| 年 | 代號樣式 | 收錄列數（全年合計） |
|---|---|---|
| 2010 | 4碼數字 | 138490 |
| 2010 | 5碼數字 | 138726 |
| 2010 | 其他 | 251 |
| 2011 | 4碼數字 | 143500 |
| 2011 | 5碼數字 | 19 |
| 2011 | 6碼數字 | 670 |
| 2011 | 其他 | 247 |
| 2025 | 4碼數字 | 206790 |
| 2025 | 5碼數字 | 1701 |
| 2025 | 6碼數字 | 2477 |
| 2025 | 其他 | 23241 |

判讀：上表若顯示某種代號樣式在 2010 年大量出現、2011 年幾乎消失（本次為 5 碼數字代號；其證券類別未經官方證實，可能是可轉債等），表示櫃買行情表的收錄範圍在 2010→2011 間改變。依設計，收錄只是正向證據，不據此推定任何證券身分；也因此 2008–2010 與之後年度的「每日收錄列數」不可直接比較。

## 9. 尚未處理、需 Codex 判定的實作選擇
0. 解析修正（第 2 次建置前）：櫃買 2008–2019 停牌檔資料列比表頭多一欄（空白的「有價證券類別」），依 2020 版欄序對齊；欄數仍不一致則停止建置。另支援民國 7 碼日期（1000929）與 HMMSS 時間（80000），`999999` 視為無效時刻（保守）。修正後官方停牌日期無法解析由 1,236 筆降為 28 筆（皆為只有復牌列、找不到停牌列）。
1. 櫃買 2020 起停牌與復牌分列，以「同代號停牌列配其後第一筆復牌列」配對（第 5 節表）。
2. 交易日曆用 FinMind TaiwanStockTradingDate（cal_util），屬 VENDOR；官方行情檔 9,265 日全部存在且解析成功。
3. daily_view 自 first_seen 起列到該市場觀測期末（含 last_seen 之後），以呈現終止證據。
