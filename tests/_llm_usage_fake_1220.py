"""AI 用量事件表的記憶體替身（2026-12-20 D05）：給用假 store 的測試混入。
行為對齊 state_store.insert_llm_usage_events／read_llm_usage_summary：event_id 重複不重複計、
token／成本缺值為 None（加總時不當 0，另計未知筆數）。真正的 SQL 由 tests/test_d05_llm_usage_events_1220.py 用 SQLite 實測。"""


class FakeUsageEvents:
    def _ev_init(self):
        if not hasattr(self, "ev"):
            self.ev = {}                 # {event_id: 事件}
            self.ev_fail_write = False   # 模擬寫入失敗
            self.ev_fail_read = False    # 模擬讀取失敗
            self.ev_inserts = 0          # 實際送出的寫入次數（批次）

    def _ev_down(self, kind):
        self._ev_init()
        return getattr(self, "ev_fail_" + kind) or bool(getattr(self, "fail_read", False))

    def insert_llm_usage_events(self, events):
        if self._ev_down("write"):
            return False
        self.ev_inserts += 1
        for e in events:
            self.ev.setdefault(e["event_id"], dict(e))
        return True

    def read_llm_usage_summary(self):
        if self._ev_down("read"):
            return ("error", None)
        agg = {}
        for e in self.ev.values():
            a = agg.setdefault((e["tpe_day"], e["provider"]), {
                "day": e["tpe_day"], "provider": e["provider"], "calls": 0, "in": None, "out": None,
                "tokens_unknown": 0, "unconfirmed": 0, "cost_usd": None, "cost_unknown": 0})
            a["calls"] += 1
            for k, src in (("in", "in_tokens"), ("out", "out_tokens")):
                if e.get(src) is not None:
                    a[k] = (a[k] or 0) + e[src]
            if e.get("in_tokens") is None or e.get("out_tokens") is None:
                a["tokens_unknown"] += 1
            if e["usage_status"] != "confirmed":
                a["unconfirmed"] += 1
            if e.get("cost_usd") is None:
                a["cost_unknown"] += 1
            else:
                a["cost_usd"] = (a["cost_usd"] or 0) + e["cost_usd"]
        last = None
        if self.ev:
            e = max(self.ev.values(), key=lambda x: (x["occurred_at"], x["event_id"]))
            last = {"at": e["occurred_at"], "provider": e["provider"], "model": e.get("model"),
                    "in": e.get("in_tokens"), "out": e.get("out_tokens"),
                    "usage_source": e["usage_source"], "usage_status": e["usage_status"]}
        return ("ok", {"daily": list(agg.values()), "last": last, "events": len(self.ev)})

    def usage_total(self, provider):
        """事件加總（供測試斷言）：{"calls","in","out"}。"""
        self._ev_init()
        rows = [e for e in self.ev.values() if e["provider"] == provider]
        return {"calls": len(rows), "in": sum(e.get("in_tokens") or 0 for e in rows),
                "out": sum(e.get("out_tokens") or 0 for e in rows)}
