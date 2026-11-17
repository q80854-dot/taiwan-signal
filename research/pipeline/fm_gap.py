"""FinMind 缺口補抓（2026-11-16 建立；2026-11-17 改為規格驅動＋驗證式續跑，與 fm_more 共用 run()）。
資料集定義在 spec.FINMIND["fm_gap"]：5 秒大盤指數、可轉債總覽、期貨價差、台指期 1 分 K、主動式 ETF 持股／異動；主檔 5 份。
未抓與理由：個股分 K／逐筆／券商分點日報（逐檔逐日、數百萬次請求；分點資料也不得上網站）；
  Every5SecondsIndex（每天約 17MB、全期約 80GB）；新聞、財報 PDF；週／月 K 與 Stock10Year（可由日資料推得）；
  券商別鉅額／權證報表；AssetSwap（0 列）。"""
import os, sys
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import fm_more

if __name__ == "__main__":
    sys.exit(1 if fm_more.run("fm_gap") else 0)
