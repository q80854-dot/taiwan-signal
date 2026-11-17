"""資料根目錄（2026-11-16）。資料一律放在環境變數 TS_DATA 指定的資料夾（例：D:\\TaiwanSignalData），不放在 Git 程式庫內；
未設定時停止執行，避免資料寫進程式庫或暫存區（上次雲端暫存區被清空的教訓）。"""
import os
DATA = os.environ.get("TS_DATA")
if not DATA:
    raise SystemExit("請先設定環境變數 TS_DATA（資料根目錄），例如執行 research/pipeline/setup_pc.ps1")
os.makedirs(DATA, exist_ok=True)
