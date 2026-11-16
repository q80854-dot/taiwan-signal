"""FinMind 請求標頭（2026-11-16 交接）。雲端時金鑰由代理注入；使用者電腦上改讀環境變數 FINMIND_TOKEN。
金鑰不得寫進程式碼、Git 或對話。沒有設定時不帶標頭（會用到免費額度，抓大量資料前務必設定）。"""
import os


def headers():
    h = {"Accept": "application/json"}
    tok = os.environ.get("FINMIND_TOKEN")
    if tok:
        h["Authorization"] = "Bearer " + tok
    return h
