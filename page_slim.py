"""送出前把 CSS／主程式的註解與行首縮排拿掉（2026-12-28）。

原始檔的註解留在 repo 給維護者看；送給瀏覽器的檔案不需要（約少兩成傳輸量，也不把內部說明送出去）。
只刪註解與行首、行尾空白，不改名、不合併敘述；字串、樣板字串、正規表示式裡的內容一個字都不動。
遇到看不懂的寫法（例如字串沒有結束）就整份照原樣送，不冒險。關閉：環境變數 DASH_SLIM=0。
"""
import re

_CSS = re.compile(r"""/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|url\(\s*[^"')\s][^)]*\)""", re.S)
_WORD = re.compile(r"[\w$\u0080-\uffff]+")
_REGEX = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/[a-z]*")
_STR = {'"': re.compile(r'"(?:\\[\s\S]|[^"\\\n])*"'), "'": re.compile(r"'(?:\\[\s\S]|[^'\\\n])*'")}
_TPL = re.compile(r"(?:\\[\s\S]|\$(?!\{)|[^`\\$])*")
# 這些字後面的「/」是正規表示式的開頭，不是除號
_KW = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "else", "do", "instanceof", "yield", "await"}


class Unsure(ValueError):
    """看不懂的寫法：呼叫端改送原文。"""


def css(s: str) -> str:
    s = _CSS.sub(lambda m: "" if m.group(0).startswith("/*") else m.group(0), s)
    return re.sub(r"[ \t]*\n\s*", "\n", s).strip() + "\n"


def js(s: str) -> str:
    out, i, n = [], 0, len(s)
    prev = ""                       # 前一個有意義的字或符號（判斷「/」是除號還是正規表示式）
    stack = []                      # 樣板字串 ${…} 裡的大括號層數；")" 前面是不是 if／while／for 的條件
    parens, last_ctl = [], False

    def nl():                       # 換行：拿掉行尾空白，多個空行只留一個
        while out and out[-1] == " ":
            out.pop()
        if out and out[-1] != "\n":
            out.append("\n")

    def tpl(k):                     # 從樣板字串內容開始讀，讀到 ` 或 ${
        m = _TPL.match(s, k)
        e = m.end()
        if e >= n:
            raise Unsure("樣板字串沒有結束")
        out.append(m.group(0))
        if s[e] == "`":
            out.append("`")
            return e + 1, "`"
        out.append("${")
        stack.append(0)
        return e + 2, "{"

    while i < n:
        c = s[i]
        if c == "\n":
            nl()
            i += 1
        elif c.isspace():
            if out and out[-1] not in (" ", "\n"):
                out.append(" ")
            i += 1
        elif c == "/" and s.startswith("//", i):
            j = s.find("\n", i)
            i = n if j < 0 else j
        elif c == "/" and s.startswith("/*", i):
            j = s.find("*/", i + 2)
            if j < 0:
                raise Unsure("註解沒有結束")
            if "\n" in s[i:j]:
                nl()
            elif out and out[-1] not in (" ", "\n"):
                out.append(" ")
            i = j + 2
        elif c == "/":
            rx = prev == "" or prev in _KW or (prev == ")" and last_ctl) or (len(prev) == 1 and prev in "(,=:[!&|?{};+-*%~^<>")
            if rx:
                m = _REGEX.match(s, i)
                if not m:
                    raise Unsure("正規表示式沒有結束")
                out.append(m.group(0))
                i, prev = m.end(), "rx"
            else:
                out.append("/")
                i, prev = i + 1, "/"
        elif c in _STR:
            m = _STR[c].match(s, i)
            if not m:
                raise Unsure("字串沒有結束")
            out.append(m.group(0))
            i, prev = m.end(), "str"
        elif c == "`":
            out.append("`")
            i, prev = tpl(i + 1)
        else:
            m = _WORD.match(s, i)
            if m:
                out.append(m.group(0))
                # 「物件.return」這種屬性名稱不是關鍵字
                prev = "." + m.group(0) if prev == "." else m.group(0)
                i = m.end()
                continue
            if c == "}" and stack and stack[-1] == 0:
                stack.pop()
                out.append("}")
                i, prev = tpl(i + 1)
                continue
            if stack and c in "{}":
                stack[-1] += 1 if c == "{" else -1
            if c == "(":
                parens.append(prev in ("if", "while", "for", "with"))
            elif c == ")":
                last_ctl = parens.pop() if parens else False
            out.append(c)
            i, prev = i + 1, c
    if stack or parens:
        raise Unsure("括號沒有對齊")
    return "".join(out).strip() + "\n"
