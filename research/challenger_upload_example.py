"""新量化（挑戰者策略）每日上傳範例。介面規格：docs/design/CHALLENGER_INTERFACE_1202.md

用法（在你的電腦上）：
  set CHALLENGER_UPLOAD_TOKEN=<與 Render 上相同的金鑰>        （Windows；macOS／Linux 用 export）
  python research/challenger_upload_example.py candidates.json

candidates.json 的格式見規格文件第一節第 2 點。金鑰只從環境變數讀取，不寫進程式或檔案。
"""
import json
import os
import sys
import urllib.request

URL = os.environ.get("CHALLENGER_UPLOAD_URL", "https://taiwan-signal.onrender.com/api/public/challenger/upload")


def main(path):
    token = (os.environ.get("CHALLENGER_UPLOAD_TOKEN") or "").strip()
    if not token:
        sys.exit("請先設定環境變數 CHALLENGER_UPLOAD_TOKEN")
    with open(path, encoding="utf-8") as f:
        payload = json.load(f)
    req = urllib.request.Request(URL, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:
        res = json.loads(e.read().decode("utf-8") or "{}")
        print(f"HTTP {e.code}")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    for b in res.get("rejected") or []:
        print(f"拒收 第 {b['index']} 筆 {b.get('ticker')}：{b['reason']}")


if __name__ == "__main__":
    main(sys.argv[1])
