"""把 app.setup_scheduler() 實際註冊的排程列成一張表（docs/ops/SCHEDULE.md）。

用法：python scripts/schedule_table.py          重新產生
      python scripts/schedule_table.py --check  只檢查文件是否和程式一致
改了排程就重新產生並一起提交；tests/test_schedule_table_1227.py 會比對，並限制同一秒啟動的工作數。
"""
import collections
import datetime as dt
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "ops" / "SCHEDULE.md"
sys.path.insert(0, str(ROOT))


class _Recorder:
    """假的排程器：只記下註冊了什麼，不執行。"""
    running = False

    def __init__(self):
        self.jobs = []

    def add_job(self, fn, trigger=None, **kw):
        self.jobs.append((kw.get("id"), fn, trigger, kw))

    def __getattr__(self, _):
        return lambda *a, **k: None


def collect():
    """回傳 [(id, fn, trigger, kwargs)]。不啟動真的排程器。"""
    import app
    rec, old = _Recorder(), app.scheduler
    env = {k: os.environ.pop(k, None) for k in ("DISABLE_SCHEDULER", "REPORT_DELIVERY_LEDGER")}
    hidden = sys.modules.pop("pytest", None)
    app.scheduler = rec
    try:
        app.setup_scheduler()
    finally:
        app.scheduler = old
        os.environ.update({k: v for k, v in env.items() if v is not None})
        if hidden is not None:
            sys.modules["pytest"] = hidden
    return rec.jobs


def fires(jobs, day):
    """這一天每一秒會同時啟動哪些固定時刻的工作：{'09:00:00': [id…]}。"""
    from apscheduler.triggers.cron import CronTrigger
    out = collections.defaultdict(list)
    for jid, _, trig, _ in jobs:
        if not isinstance(trig, CronTrigger):
            continue
        now = dt.datetime.combine(day, dt.time(), trig.timezone)
        end, prev = now + dt.timedelta(days=1), None
        while True:
            t = trig.get_next_fire_time(prev, now)
            if t is None or t >= end:
                break
            out[t.strftime("%H:%M:%S")].append(jid)
            prev, now = t, t + dt.timedelta(seconds=1)
    return out


def _what(fn):
    text = (getattr(fn, "__doc__", None) or "").strip().split("\n")[0]
    text = re.sub(r"^★?\s*(\d{4}-)?\d{1,2}[-/]\d{2}\s*[：:]?\s*", "", text)          # 去掉說明開頭的星號與日期
    for mark in ("。", "；", "——"):
        text = text.split(mark)[0]
    text = re.sub(r"[（(][^（）()]*(docs/|使用者)[^（）()]*[）)]", "", text)               # 去掉「誰核准、文件在哪」的括號
    if len(text) > 60:                                                                # 太長就在標點處斷，不要切在字中間
        cut = max(text.rfind(c, 0, 60) for c in "，、：（；")
        text = text[:cut if cut > 15 else 60].rstrip("，、：（；") + "…"
    return text.replace("|", "／").rstrip("：:， ") or f"`{getattr(fn, '__name__', '?')}`"


_DAY = {"mon-fri": "週一至五", "mon-sat": "週一至六", "*": "每天", "sun": "週日", "sat,sun": "週六、日"}


def _when(trig, kw):
    from apscheduler.triggers.cron import CronTrigger
    if isinstance(trig, CronTrigger):
        f = {x.name: str(x) for x in trig.fields}
        sec = "" if f["second"] == "0" else f"，第 {f['second']} 秒"
        clock = f"{int(f['hour']):02d}:{int(f['minute']):02d}" if f["hour"].isdigit() and f["minute"].isdigit() else f"{f['hour']} 時，分 {f['minute']}"
        dom = f"每月 {f['day']} 日 " if f["day"] != "*" else ""
        return f"{dom or _DAY.get(f['day_of_week'], f['day_of_week']) + ' '}{clock}{sec}"
    if trig == "interval":
        return "每 " + "、".join(f"{kw[k]} {n}" for k, n in (("hours", "小時"), ("minutes", "分鐘"), ("seconds", "秒")) if kw.get(k))
    return "開機後一次"


def render(jobs):
    from apscheduler.triggers.cron import CronTrigger
    kind = lambda t: 0 if isinstance(t, CronTrigger) else 1 if t == "interval" else 2
    rows = sorted(((kind(t), _when(t, kw), jid, _what(fn)) for jid, fn, t, kw in jobs), key=lambda r: (r[0], r[2]))
    busy = max((len(v), k) for k, v in fires(jobs, dt.date(2026, 12, 28)).items())
    out = ["# 排程一覽", "", "由 `python scripts/schedule_table.py` 從程式產生，不要手改。時間都是台北時間；國定假日由各工作自己判斷跳過。", "",
           f"共 {len(rows)} 個。交易日同一秒最多同時啟動 {busy[0]} 個。", ""]
    for k, title in ((0, "固定時刻"), (1, "固定間隔"), (2, "開機後執行一次")):
        out += [f"## {title}", "", "| 工作 | 時間 | 內容 |", "|---|---|---|"]
        out += [f"| `{jid}` | {when} | {what} |" for kk, when, jid, what in rows if kk == k] + [""]
    return "\n".join(out)


def main():
    os.environ["DISABLE_SCHEDULER"] = "1"
    text = render(collect())
    if "--check" in sys.argv:
        same = DOC.exists() and DOC.read_text(encoding="utf-8") == text
        print("一致" if same else "docs/ops/SCHEDULE.md 和程式不一致，請執行 python scripts/schedule_table.py")
        return 0 if same else 1
    DOC.write_text(text, encoding="utf-8", newline="\n")
    print(f"已產生 {DOC.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
