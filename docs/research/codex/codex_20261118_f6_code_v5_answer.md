第 4 輪提出的兩點均已解決，這次審查未發現需要再修正的新問題。

- [parse_one](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:145) 的上市與上櫃日期正規式均改用 `[0-9]`，與獨立核對一致。測試涵蓋上市表名及上櫃表內的全形數字日期；依正規式，兩者均會回傳 `date_mismatch`。
- [verify_samples](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:540) 依獨立重算的類別與官方出現市場求出預期使用市場，再同時核對輸出及 `samples.json`。新增測試也涵蓋 U1 兩處同時改成相同錯值的情況。

本次依要求只讀取本機，未連網，也未執行測試；「91 項全過」採用題述結果，未自行驗證。

F6 程式判定：可執行