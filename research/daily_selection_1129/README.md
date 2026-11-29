# 每日訊號選取研究（2026-11-29）程式

報告：`docs/research/DAILY_SELECTION_STUDY_1129.md`。輸入為網站匯出的影子資料 CSV（不納入版本庫）。

```
pip install pandas scipy statsmodels
python s1_filter_groups.py shadow_all_all_YYYYMMDD.csv            # 篩選關卡同日配對比較
python s2_score_and_topk.py shadow_all_all_YYYYMMDD.csv            # 分數 IC／迴歸／級距、每天取前 k vs 隨機
python s3_features_walkforward_power.py shadow_all_all_YYYYMMDD.csv # 57 特徵 FDR、walk-forward、檢定力、實際推出
python s4_icc_regime_sent.py shadow_all_all_YYYYMMDD.csv            # 組內相關、情緒分組、實際推出 vs 合格池
python s5_loss_attribution.py shadow_all_all_YYYYMMDD.csv           # −26R 虧損歸因（docs/research/LOSS_ATTRIBUTION_1129.md）
```
亂數種子固定，可完整重現。之後依報告第五節「事先登記的評估計畫」，只用 sample_slot 為 2200／0600_fallback 的資料重跑。
