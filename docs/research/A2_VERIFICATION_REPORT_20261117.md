# A2 歷史證券母檔 驗證報告 第 3 版（build `20261117T110501Z_7937`；Codex 實作審查第 3 輪判定 A2 可結案）

> 建置程式 commit `311550c87171a151e72eb02a400d0c76d523d3e7`、security_master.py SHA-256 `3b7d77753ecf1728ab6a3922378eff2cbc417ca67aa860ce5cbc25f1eeaec784`、建置時未提交變更：`無`。
> 依設計第 6 版第 8 節與 Codex 實作審查第 1 輪產出；數字皆由程式計算。本報告不構成訊號、建立訓練資料、模型訓練或回測的許可。
> 相依程式雜湊：security_master_report.py `41d52580913e005673180db06723062ed308a146794be9bcdd0aa55b745de7ea`；tests/security_master_check.py `0812adc1e06c66ae2f07a1377fb10c14762c77d73ae97f4772a7eb994eb31b4c`；cal_util.py `ccb8d5fa74168fdc0e981caa0e24d2249503584ab9245d0610cc99c364a502c6`。

## 1. 行情解析與交易日曆
| 市場 | 狀態 | 日數 |
|---|---|---|
| tpex | ok | 4633 |
| twse | ok | 4632 |

交易日曆來源：FinMind TaiwanStockTradingDate（VENDOR），快照 `fe2d3ba3fbc8`。
反向差集（資料夾內有行情檔、但不在交易日曆的日期）：{'twse': [], 'tpex': []}

格式修復與去重紀錄：[{'source': 'twse', 'duplicate_rows_removed': 0}, {'file': 'tpex\\raw\\halt_2011.json', 'repair': 'insert_blank_category_column', 'rows': 5}, {'file': 'tpex\\raw\\halt_2012.json', 'repair': 'insert_blank_category_column', 'rows': 8}, {'file': 'tpex\\raw\\halt_2013.json', 'repair': 'insert_blank_category_column', 'rows': 6}, {'file': 'tpex\\raw\\halt_2014.json', 'repair': 'insert_blank_category_column', 'rows': 7}, {'file': 'tpex\\raw\\halt_2015.json', 'repair': 'insert_blank_category_column', 'rows': 1}, {'file': 'tpex\\raw\\halt_2016.json', 'repair': 'insert_blank_category_column', 'rows': 267}, {'file': 'tpex\\raw\\halt_2017.json', 'repair': 'insert_blank_category_column', 'rows': 112}, {'file': 'tpex\\raw\\halt_2018.json', 'repair': 'insert_blank_category_column', 'rows': 589}, {'file': 'tpex\\raw\\halt_2019.json', 'repair': 'insert_blank_category_column', 'rows': 218}, {'source': 'tpex', 'duplicate_rows_removed': 0}]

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
| 市場 | in_table | 成交量 | 日數 |
|---|---|---|---|
| tpex | 0 | n/a | 1 |
| tpex | 1 | volume_positive | 196 |
| tpex | 1 | volume_zero | 186 |
| twse | 1 | volume_positive | 268 |
| twse | 1 | volume_zero | 435 |

「停牌事件日仍有成交」原文樣本（日期、市場、代號、事件原文 [起日, 起時, 復日, 復時]、配對）：
- 2023-02-24 tpex 1258：['112/02/23', '8:00', '112/02/24', '8:00']，paired_rows，來源 `tpex\raw\halt_2023.json#1+tpex\raw\halt_2023.json#2`
- 2019-05-22 tpex 1336：['108/05/21', '8:00', '108/05/22', '8:00']，paired_rows，來源 `tpex\raw\halt_2019.json#1+tpex\raw\halt_2019.json#2`
- 2019-01-29 tpex 1566：['108/01/28', '8:00', '108/01/29', '8:00']，paired_rows，來源 `tpex\raw\halt_2019.json#3+tpex\raw\halt_2019.json#4`
- 2025-10-02 tpex 1570：['114/10/01', '8:00', '114/10/02', '8:00']，paired_rows，來源 `tpex\raw\halt_2025.json#7+tpex\raw\halt_2025.json#8`
- 2016-05-10 tpex 1584：['105/05/09', '8:00', '105/05/10', '8:00']，paired_rows，來源 `tpex\raw\halt_2016.json#1+tpex\raw\halt_2016.json#2`
- 2021-03-17 tpex 1777：['110/03/16', '8:00', '110/03/17', '8:00']，paired_rows，來源 `tpex\raw\halt_2021.json#1+tpex\raw\halt_2021.json#2`
判讀：`halt_event_on_date` 包含盤中停牌、復牌邊界日與時段未核對（session_dependent）情形；不推定整日停牌或整日可成交。

## 3. 觀測區段、身分待查與跨市場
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

身分待查候選：{'cross_market_sequential': 84, 'long_absence_alert': 157, 'name_change': 277}；標 `identity_link_unconfirmed` 的區段：168
同日同代號兩市場收錄：0
轉板候選：84；有中間交易日：1；無中間交易日：83

## 4. 終止事件
| 官方終止（S4）連結 | 筆數 |
|---|---|
| after_last_seen | 202 |
| before_first_seen | 3 |
| in_segment | 2 |
| no_segment | 272 |

**終止後仍被收錄（TERMINATION_CONFLICT）完整清單**：
| 市場 | 代號 | 終止清單名稱 | 終止日原文 | 終止日 | 來源檔 | 衝突日數 | 首個衝突日 | 末個衝突日 | first_seen | last_seen |
|---|---|---|---|---|---|---|---|---|---|---|
| tpex | 4801 | 碼斯特科技股份有限公司 | 96-10-24 | 2007-10-24 | delist_2007__F20261117T035219.json.gz | 1299 | 2008-01-02 | 2013-04-29 | 2008-01-02 | 2013-04-29 |
| tpex | 5204 | 得捷股份有限公司 | 97-04-29 | 2008-04-29 | delist_2008__F20261117T035219.json.gz | 806 | 2008-04-29 | 2011-08-04 | 2008-04-29 | 2011-08-04 |
| tpex | 5207 | 飛雅高科技股份有限公司 | 96-05-29 | 2007-05-29 | delist_2007__F20261117T035219.json.gz | 254 | 2008-01-02 | 2009-02-02 | 2008-01-02 | 2009-02-02 |
| tpex | 5318 | 佳鼎科技股份有限公司 | 98-09-08 | 2009-09-08 | delist_2009__F20261117T035219.json.gz | 780 | 2009-09-08 | 2012-11-05 | 2008-01-02 | 2012-11-05 |
| tpex | 5414 | 磐英科技股份有限公司 | 97-04-28 | 2008-04-28 | delist_2008__F20261117T035219.json.gz | 75 | 2008-01-02 | 2008-04-25 | 2008-01-02 | 2008-04-25 |

處置：保留終止事件與行情觀測兩項官方證據、衝突旗標與逐日排除；成因（疑為代號重新使用或重新掛牌）列後續調查。

供應商終止（S5）連結：{'after_last_seen|market_inferred': 275, 'in_segment|market_inferred': 28, 'link_conflict': 413, 'before_first_seen|market_inferred': 10}

## 5. 官方停牌事件
| 來源機構 | 事件市場 | 配對 | 筆數 |
|---|---|---|---|
| tpex | emerging | paired_rows | 33 |
| tpex | tpex | paired_rows | 2102 |
| tpex | tpex | resume_row_ambiguous | 1 |
| tpex | tpex | resume_row_without_start | 23 |
| tpex | tpex | start_row | 14 |
| tpex | tpex_board_unknown | paired_rows | 574 |
| tpex | tpex_board_unknown | resume_row_ambiguous | 2 |
| tpex | tpex_board_unknown | resume_row_without_start | 5 |
| tpex | tpex_board_unknown | same_row | 26 |
| tpex | tpex_board_unknown | start_row | 32 |
| twse | twse | same_row | 7225 |
| twse | twse | start_row | 35 |

| 事件市場 | 連結 | 筆數 |
|---|---|---|
| emerging | emerging_event | 33 |
| tpex | in_segment | 113 |
| tpex | no_segment | 2003 |
| tpex | unparsable_halt | 24 |
| tpex_board_unknown | board_unknown_no_segment | 508 |
| tpex_board_unknown | in_segment|board_inferred_from_observation | 124 |
| tpex_board_unknown | unparsable_halt | 7 |
| twse | in_segment | 262 |
| twse | no_segment | 6998 |

2023（依事件起日當天是否在證交所行情表判定市場）：官方證交所事件 7 筆；FinMind 事件 254 筆，其中起日當天代號在證交所行情表者 7 筆。
FinMind 有、官方無：[]；官方有、FinMind 無：[]。
參考：6885 是否在櫃買來源的興櫃事件中：[('6885', '2023-12-21')]
判讀：差集只列出、不據此升降涵蓋等級；即使差集為零，也不足以升級全年全市場涵蓋。

## 6. 停牌涵蓋矩陣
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

## 7. 排除統計（逐年、逐市場；分母＝daily_view 該年該市場列數，即區段日，已去重）
| reason_code | 排除紀錄筆數 |
|---|---|
| EMERGING_NO_HISTORY | 1 |
| EVENT_LINK_UNRESOLVED | 29746 |
| HALT_COVERAGE_UNKNOWN | 38 |
| HALT_END_UNKNOWN | 32 |
| TERMINATION_CONFLICT | 3214 |
| TERMINATION_UNCONFIRMED | 3048 |
| TRANSFER_UNCONFIRMED | 1 |
| TYPE_UNKNOWN_ON_DATE | 5661 |

| 市場 | 年 | 區段日（分母） | 被排除區段日 | 比例 | EVENT_LINK_UNRESOLVED | HALT_COVERAGE_UNKNOWN | HALT_END_UNKNOWN | TERMINATION_CONFLICT | TERMINATION_UNCONFIRMED | TRANSFER_UNCONFIRMED | TYPE_UNKNOWN_ON_DATE |
|---|---|---|---|---|---|---|---|---|---|---|---|
| tpex | 2008 | 370517 | 370517 | 100.0% | 0 | 370517 | 0 | 728 | 113875 | 0 | 370517 |
| tpex | 2009 | 530438 | 530438 | 100.0% | 312 | 530438 | 0 | 574 | 280013 | 0 | 530438 |
| tpex | 2010 | 830253 | 830253 | 100.0% | 557 | 830253 | 0 | 753 | 532606 | 0 | 830253 |
| tpex | 2011 | 849367 | 849367 | 100.0% | 955 | 849367 | 0 | 624 | 689358 | 0 | 849367 |
| tpex | 2012 | 871033 | 871033 | 100.0% | 1000 | 871033 | 0 | 460 | 697983 | 0 | 871033 |
| tpex | 2013 | 865728 | 865728 | 100.0% | 1208 | 865728 | 0 | 75 | 686989 | 0 | 865728 |
| tpex | 2014 | 880696 | 880696 | 100.0% | 1240 | 880696 | 0 | 0 | 692738 | 0 | 880696 |
| tpex | 2015 | 875116 | 875116 | 100.0% | 1220 | 875116 | 1 | 0 | 681736 | 0 | 875116 |
| tpex | 2016 | 884731 | 884731 | 100.0% | 1470 | 884731 | 244 | 0 | 681736 | 0 | 884731 |
| tpex | 2017 | 899625 | 899625 | 100.0% | 2133 | 899625 | 246 | 0 | 687324 | 0 | 899625 |
| tpex | 2018 | 914555 | 914555 | 100.0% | 2367 | 914555 | 247 | 0 | 690118 | 0 | 914555 |
| tpex | 2019 | 915012 | 915012 | 100.0% | 2755 | 915012 | 242 | 0 | 676148 | 0 | 915012 |
| tpex | 2020 | 939394 | 939394 | 100.0% | 3064 | 939394 | 245 | 0 | 685301 | 0 | 939394 |
| tpex | 2021 | 944158 | 944158 | 100.0% | 3549 | 944158 | 244 | 0 | 685095 | 0 | 944158 |
| tpex | 2022 | 957199 | 957199 | 100.0% | 3690 | 957199 | 246 | 0 | 693141 | 0 | 957199 |
| tpex | 2023 | 935580 | 935580 | 100.0% | 3585 | 935580 | 239 | 0 | 676042 | 0 | 935580 |
| tpex | 2024 | 954777 | 954777 | 100.0% | 3960 | 954777 | 242 | 0 | 685885 | 0 | 954777 |
| tpex | 2025 | 970942 | 970942 | 100.0% | 4131 | 970942 | 243 | 0 | 689748 | 0 | 970942 |
| tpex | 2026 | 846184 | 846184 | 100.0% | 3710 | 846184 | 211 | 0 | 594403 | 0 | 846184 |
| twse | 2008 | 184471 | 184471 | 100.0% | 0 | 184471 | 0 | 0 | 1634 | 102 | 184471 |
| twse | 2009 | 192743 | 192743 | 100.0% | 312 | 192743 | 0 | 0 | 2915 | 62 | 192743 |
| twse | 2010 | 202552 | 202552 | 100.0% | 557 | 202552 | 0 | 0 | 4835 | 0 | 202552 |
| twse | 2011 | 211473 | 211473 | 100.0% | 741 | 211473 | 0 | 0 | 7240 | 0 | 211473 |
| twse | 2012 | 224391 | 224391 | 100.0% | 750 | 224391 | 0 | 0 | 9092 | 0 | 224391 |
| twse | 2013 | 226547 | 226547 | 100.0% | 962 | 226547 | 10 | 0 | 10865 | 0 | 226547 |
| twse | 2014 | 237169 | 237169 | 100.0% | 992 | 237169 | 380 | 0 | 13325 | 0 | 237169 |
| twse | 2015 | 240681 | 240681 | 100.0% | 976 | 240681 | 488 | 0 | 15050 | 0 | 240681 |
| twse | 2016 | 252493 | 252493 | 100.0% | 1157 | 252493 | 488 | 0 | 18412 | 0 | 252493 |
| twse | 2017 | 269680 | 269680 | 100.0% | 1641 | 269680 | 492 | 0 | 20748 | 0 | 269680 |
| twse | 2018 | 284757 | 284757 | 100.0% | 1873 | 284757 | 494 | 0 | 23186 | 0 | 284757 |
| twse | 2019 | 292510 | 292510 | 100.0% | 2271 | 292510 | 484 | 0 | 26224 | 0 | 292510 |
| twse | 2020 | 304518 | 304518 | 100.0% | 2574 | 304518 | 490 | 0 | 30398 | 0 | 304518 |
| twse | 2021 | 311285 | 311285 | 100.0% | 2865 | 311285 | 488 | 0 | 34141 | 0 | 311285 |
| twse | 2022 | 326106 | 326106 | 100.0% | 3160 | 326106 | 492 | 0 | 38264 | 0 | 326106 |
| twse | 2023 | 326830 | 326830 | 100.0% | 3107 | 326830 | 478 | 0 | 39927 | 0 | 326830 |
| twse | 2024 | 343809 | 343809 | 100.0% | 3701 | 343809 | 484 | 0 | 42243 | 0 | 343809 |
| twse | 2025 | 360499 | 360499 | 100.0% | 4001 | 360499 | 486 | 0 | 44547 | 0 | 360499 |
| twse | 2026 | 323959 | 323959 | 100.0% | 3692 | 323959 | 416 | 0 | 40332 | 0 | 323959 |

每個區段日同時命中的排除原因數分布：{2: 9044572, 3: 12282359, 4: 24847}

`possible_trade_day`＝0。**已驗證普通股交易日子集：空集合**（類別證據只有 ['2026-11-14']，非觀測交易日）。不宣稱已建立歷史普通股母體，排除統計不代表倖存者偏差已消除。

## 8. A1 候選欄位與母檔一致性（上櫃；隨機抽樣 200 個 4 碼代號，seed=7）
| 資料集 | 情況 | 代號×日 |
|---|---|---|
| TaiwanStockInstitutionalInvestorsBuySell | FinMind 有列、櫃買表未收錄 | 28934 |
| TaiwanStockInstitutionalInvestorsBuySell | 兩者皆有 | 308994 |
| TaiwanStockInstitutionalInvestorsBuySell | 櫃買表收錄、FinMind 無列 | 108266 |
| TaiwanStockMarginPurchaseShortSale | FinMind 有列、櫃買表未收錄 | 38462 |
| TaiwanStockMarginPurchaseShortSale | 兩者皆有 | 493423 |
| TaiwanStockMarginPurchaseShortSale | 櫃買表收錄、FinMind 無列 | 106281 |
| TaiwanStockPrice | FinMind 有列、櫃買表未收錄 | 38664 |
| TaiwanStockPrice | 兩者皆有 | 594960 |
| TaiwanStockPrice | 櫃買表收錄、FinMind 無列 | 4744 |

判讀：「FinMind 有列、櫃買表未收錄」的日子不屬於上櫃觀測，A1 候選欄位在這些日子不可用；「櫃買表收錄、FinMind 無列」為 NULL，不補值。

## 8b. 櫃買 2010 與 2011 收錄組成（代號樣式只是描述）
| 年 | 代號樣式 | 收錄列數 |
|---|---|---|
| 2010 | 4碼數字 | 138490 |
| 2010 | 5碼數字 | 138726 |
| 2010 | 其他 | 251 |
| 2011 | 4碼數字 | 143500 |
| 2011 | 5碼數字 | 19 |
| 2011 | 6碼數字 | 670 |
| 2011 | 其他 | 247 |

2010-12-31 櫃買表 5 碼代號樣本（代號、名稱、來源檔）：[('70639', '國泰TA', 'tpex_daily\\raw\\otc_2010-12-31.json')]
判讀：只能確認代號樣式組成在 2010→2011 明顯改變；證券類別與正式收錄規則未經官方證實。

## 9. F11
6488：[('tpex:6488:obs1', '2015-09-25', '2026-11-16')]；[('2015-09-25', 'tpex', '1', 'volume_positive', 'coverage_unknown')]
早於 first_seen 只證明這份行情觀測不足，不能證明當時不存在該證券；維持不可用、成因未證實。

## 10. 整合驗證檢查
| 結果 | 檢查 |
|---|---|
| 通過 | 所有轉板候選（含無中間交易日）兩區段皆標 identity_link_unconfirmed |
| 通過 | 官方終止未連結 272 筆皆產生 EVENT_LINK_UNRESOLVED |
| 通過 | TERMINATION_CONFLICT 排除 3214 列＝daily_view 衝突旗標日數 |
| 通過 | 日期解析失敗的官方停牌事件全部未指派區段 |
| 通過 | 興櫃停牌事件不連結上櫃區段 |
| 通過 | quote_observation 主鍵 (date, market, code) 重複＝0 |
| 通過 | daily_view in_table=1 列數 8,498,501＝quote_observation 主鍵數 8,498,501 |
| 通過 | 類別未知但無 TYPE_UNKNOWN_ON_DATE 的區段日＝0 |

## 11. 實作選擇（供審）
1. 停牌配對：同代號未結事件中、起日 ≤ 復牌日者恰好一筆才配對；兩筆以上標歧義不配對；完全相同列去重（計數見第 1 節）。
2. 欄位錯位修復只限：櫃買、2008–2019、表頭為舊版 7 欄、資料列 8 欄且第 2 欄全空；其他欄數不符停止建置。
3. 櫃買停牌類別空白（2008–2019）→ `tpex_board_unknown`：只在事件起日落在上櫃觀測區段內時連結（`board_inferred_from_observation`），否則未指派。
4. 交易日曆為 VENDOR；反向差集見第 1 節。daily_view 自 first_seen 列到市場期末；區段外未收錄不代表未掛牌。
