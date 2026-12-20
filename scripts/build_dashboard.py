"""把 templates/dashboard/ 的分段原始檔依檔名順序串接成 templates/dashboard.html。

2026-12-05 拆檔（降低一人維護負擔）：
  · 要改首頁，改 templates/dashboard/ 底下的分段檔，再執行 `python scripts/build_dashboard.py`。
  · templates/dashboard.html 是產物，仍提交進 repo：正式環境、assets.py 拆檔快取、既有測試都照舊讀它。
  · 分段只是逐字切開，串接結果與拆檔前逐位元相同，瀏覽器收到的仍是同一個 <script>，沒有載入順序問題。
  · tests/test_dashboard_build.py 會檢查兩者一致；直接改 dashboard.html 而沒改分段檔，CI 會失敗。
檔名規則：兩位數字（可再加一個小寫字母，如 35a）開頭決定順序（00 頁首、1x 樣式、20 版面、3x～4x 主程式、90 結尾）；.js 檔是主程式
<script> 內的純 JavaScript，每段都要能單獨通過語法檢查（切點落在最上層敘述之間）。

用法：
  python scripts/build_dashboard.py          # 重新產生 dashboard.html
  python scripts/build_dashboard.py --check  # 只檢查是否一致（不寫檔），不一致或產物不存在回傳 1
"""
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARTS_DIR = os.path.join(ROOT, "templates", "dashboard")
OUT = os.path.join(ROOT, "templates", "dashboard.html")
# 12/20：序號後可加一個小寫字母（例如 35a-、35b-）把大檔接著切開，排在同號原檔之後（"-" 排序在字母前）
_PART = re.compile(r"([0-9]{2}[a-z]?)-[a-z0-9-]+\.(html|js)")    # 一律 fullmatch（$ 會放過結尾換行）
_USAGE = "用法：python scripts/build_dashboard.py [--check]"


class PartsError(Exception):
    """分段目錄不符合規則（建置與測試共用同一套檢查）。"""


def part_names():
    """檢查分段目錄並回傳依序串接的檔名。目錄裡每個項目都必須是符合命名規則的一般檔案，
    不會有「放了檔案卻沒被串接」的情況；序號不可重複；必須有 00 頁首、20 版面、至少一段 .js、90 結尾。"""
    names = sorted(os.listdir(PARTS_DIR))
    bad = [repr(n) for n in names if not _PART.fullmatch(n)]
    if bad:
        raise PartsError(f"分段目錄有不符合命名規則（兩位數字-小寫英數.html／.js）的項目：{', '.join(bad)}")
    notfile = [n for n in names if not os.path.isfile(os.path.join(PARTS_DIR, n))
               or os.path.islink(os.path.join(PARTS_DIR, n))]
    if notfile:
        raise PartsError(f"分段必須是一般檔案（不可是資料夾或連結）：{', '.join(notfile)}")
    nums = [n.split("-", 1)[0] for n in names]
    dup = sorted({x for x in nums if nums.count(x) > 1})
    if dup:
        raise PartsError(f"分段序號重複：{', '.join(dup)}（串接順序會不明確）")
    js = [n for n in names if n.endswith(".js")]
    if not names or not names[0].startswith("00-") or not any(n.startswith("90-") for n in names) \
            or not any(n.startswith("20-") for n in names) or not js:
        raise PartsError("分段缺少必要段落：需有 00 頁首、20 版面、至少一段 .js 主程式、90 結尾")
    if any(n[:1] not in "34" for n in js):
        raise PartsError("主程式 .js 分段的序號必須是 30～49")
    # .html 分段只能在主程式之前（00～20，20 版面結尾開啟 <script>）或之後（90～99）；
    # 放在 21～89 會被串進 <script> 裡，卻不受 JS 語法檢查
    mid = [n for n in names if n.endswith(".html") and 21 <= int(n[:2]) <= 89]
    if mid:
        raise PartsError(f".html 分段序號必須是 00～20 或 90～99：{', '.join(mid)}")
    return names


def _read_part(n: str) -> str:
    with open(os.path.join(PARTS_DIR, n), encoding="utf-8", newline="") as f:
        t = f.read()
    if not t.strip():
        raise PartsError(f"{n} 是空的")
    if t.startswith("\ufeff"):
        raise PartsError(f"{n} 開頭有 BOM（UTF-8 帶簽章）：請存成不帶 BOM 的 UTF-8，否則會被串進頁面中間")
    if "\r" in t:
        raise PartsError(f"{n} 含 CR（Windows 換行）：請存成 LF 換行")
    if not t.endswith("\n"):
        raise PartsError(f"{n} 結尾缺換行：串接後會和下一段黏在同一行")
    return t


def build() -> str:
    """串接全部分段，並確認實際的主程式 <script> 正好是全部 .js 分段：
    最後一段 .html 前段以 <script> 結尾、.js 之後第一段以 </script> 開頭，中間沒有夾其他東西。"""
    names = part_names()
    texts = {n: _read_part(n) for n in names}
    first = next(i for i, n in enumerate(names) if n.endswith(".js"))
    last = max(i for i, n in enumerate(names) if n.endswith(".js"))
    if any(not n.endswith(".js") for n in names[first:last + 1]):
        raise PartsError("主程式 .js 分段之間不可夾 .html 分段")
    if not texts[names[first - 1]].rstrip().endswith("<script>") or not names[last + 1].startswith("90-") \
            or not texts[names[last + 1]].startswith("</script>"):
        raise PartsError("主程式前一段必須以 <script> 結尾、後一段必須是 90 結尾段並以 </script> 開頭")
    _check_script_position("".join(texts[n] for n in names[:first]))
    return "".join(texts[n] for n in names)


# 這些元素裡的 <script> 瀏覽器不會執行（或根本不會當成標籤解析）
_INERT = {"template", "noscript", "textarea", "title", "xmp", "noembed", "noframes", "iframe", "object",
          "svg", "math", "select", "style", "plaintext"}


def _check_script_position(pre: str) -> None:
    """用 HTML 解析器確認主程式的 <script> 真的是一個標籤（不在註解裡），且不在 <template>、<noscript>
    等不會執行腳本的元素裡（Codex 12/05 第5、6輪）。pre＝主程式之前的全部分段，以 <script> 結尾。"""
    from html.parser import HTMLParser

    class _P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.open, self.last = {}, None

        def handle_starttag(self, tag, attrs):
            if tag == "script":
                self.last = (self.getpos(), sum(self.open.values()))
            elif tag in _INERT:
                self.open[tag] = self.open.get(tag, 0) + 1

        def handle_endtag(self, tag):
            if self.open.get(tag):
                self.open[tag] -= 1
    p = _P()
    p.feed(pre)
    head = pre.rstrip()                             # 主程式標籤之後可能還有空白行（已確認去掉空白後以 <script> 結尾）
    line = head.count("\n") + 1                    # 解析器的行號從 1 起算、欄位從 0 起算
    col = len(head) - (head.rfind("\n") + 1) - len("<script>")
    if not p.last or p.last[0] != (line, col):
        raise PartsError("主程式的 <script> 沒有被解析成標籤（可能落在沒關閉的 HTML 註解裡），瀏覽器不會執行主程式")
    if p.last[1]:
        raise PartsError("主程式的 <script> 落在 <template>／<noscript> 等不會執行腳本的元素裡")


def main_script() -> str:
    """主程式 <script> 的完整內容（所有 .js 分段依序串接），供整段語法檢查。"""
    return "".join(_read_part(n) for n in part_names() if n.endswith(".js"))


def current():
    """目前的產物；不存在時回傳 None。"""
    try:
        with open(OUT, encoding="utf-8", newline="") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _write_atomic(html: str) -> None:
    """同目錄唯一暫存檔寫完再換名：避免讀到寫一半的檔案，兩個建置同時執行也不會互相覆寫暫存檔。"""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(OUT), prefix=".dashboard.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(html)
        os.replace(tmp, OUT)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main(argv) -> int:
    unknown = [a for a in argv if a != "--check"]
    if unknown:
        print(f"不認得的參數：{' '.join(unknown)}\n{_USAGE}")
        return 2
    try:
        html = build()
    except PartsError as e:
        print(f"分段檔有問題：{e}")
        return 1
    if "--check" in argv:
        cur = current()
        if cur is None:
            print("templates/dashboard.html 不存在：請執行 python scripts/build_dashboard.py 產生")
            return 1
        if html != cur:
            print("templates/dashboard.html 與 templates/dashboard/ 分段檔不一致：請改分段檔後執行 "
                  "python scripts/build_dashboard.py")
            return 1
        print("一致")
        return 0
    _write_atomic(html)
    print(f"已產生 templates/dashboard.html（{len(part_names())} 段，{html.count(chr(10))} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
