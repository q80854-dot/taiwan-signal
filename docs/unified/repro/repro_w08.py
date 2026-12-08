"""W08 缺陷重現（合成資料、暫存 SQLite、外連封鎖）。用法：python docs/unified/repro/repro_w08.py .  [--any-sha]
只呼叫 risk_manager 的純函式，不跑掃描、不碰正式資料。結束碼：全部重現＝0。"""
import os, sys, inspect
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolate
_isolate.setup(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else ".")
import risk_manager as rm
_isolate.verify()
R = _isolate.Results()
r = rm.check_market_circuit_breaker({"index": {"twii": {"source": "twse"}, "vix": {"source": "cboe"}}})
R.check("TS-007_partial_fields_available",
        r.get("data_available") is True and r.get("level") == "normal" and r.get("twii_chg") == 0.0 and r.get("vix") == 20.0,
        f"只有 source 欄位 → { {k: r.get(k) for k in ('level', 'twii_chg', 'vix', 'data_available')} }（輔助檢查函式層級；正式發訊路徑另見矩陣說明）")
m = rm.check_margin_usage([{"risk_pct": 1.0, "position_value": 1000}])   # 缺 risk_twd
R.check("V17_missing_risk_twd_as_zero", m.get("total_risk_twd") == 0,
        f"一筆部位缺 risk_twd → total_risk_twd={m.get('total_risk_twd')}（缺值被當 0，不是拒絕）")
R.finish()
