"""把 templates/dashboard/ 的分段原始檔依檔名順序串接成 templates/dashboard.html。

2026-12-05 拆檔（降低一人維護負擔）：
  · 要改首頁，改 templates/dashboard/ 底下的分段檔，再執行 `python scripts/build_dashboard.py`。
  · templates/dashboard.html 是產物，仍提交進 repo：正式環境、assets.py 拆檔快取、既有測試都照舊讀它。
  · 分段只是逐字切開，串接結果與拆檔前逐位元相同，瀏覽器收到的仍是同一個 <script>，沒有載入順序問題。
  · tests/test_dashboard_build.py 會檢查兩者一致；直接改 dashboard.html 而沒改分段檔，CI 會失敗。
檔名規則：兩位數字開頭決定順序（00 頁首、1x 樣式、20 版面、3x～4x 主程式、90 結尾）；.js 檔是主程式
<script> 內的純 JavaScript，每段都要能單獨通過語法檢查（切點落在最上層敘述之間）。

用法：
  python scripts/build_dashboard.py          # 重新產生 dashboard.html
  python scripts/build_dashboard.py --check  # 只檢查是否一致（不寫檔），不一致回傳 1
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARTS_DIR = os.path.join(ROOT, "templates", "dashboard")
OUT = os.path.join(ROOT, "templates", "dashboard.html")
_PART = re.compile(r"^[0-9]{2}-[a-z0-9-]+\.(html|js)$")


def part_names():
    return sorted(n for n in os.listdir(PARTS_DIR) if _PART.match(n))


def build() -> str:
    out = []
    for n in part_names():
        with open(os.path.join(PARTS_DIR, n), encoding="utf-8", newline="") as f:
            t = f.read()
        if t.startswith("\ufeff"):
            raise SystemExit(f"{n} 開頭有 BOM（UTF-8 帶簽章）：請存成不帶 BOM 的 UTF-8，否則會被串進頁面中間")
        if "\r" in t:
            raise SystemExit(f"{n} 含 CR（Windows 換行）：請存成 LF 換行")
        if t and not t.endswith("\n"):
            raise SystemExit(f"{n} 結尾缺換行：串接後會和下一段黏在同一行")
        out.append(t)
    return "".join(out)


def current() -> str:
    with open(OUT, encoding="utf-8", newline="") as f:
        return f.read()


def main(argv) -> int:
    html = build()
    if "--check" in argv:
        if html != current():
            print("templates/dashboard.html 與 templates/dashboard/ 分段檔不一致：請改分段檔後執行 "
                  "python scripts/build_dashboard.py")
            return 1
        print("一致")
        return 0
    tmp = OUT + ".tmp"                      # 先寫暫存檔再換名，避免讀到寫一半的檔案
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(html)
    os.replace(tmp, OUT)
    print(f"已產生 templates/dashboard.html（{len(part_names())} 段，{html.count(chr(10))} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
