# gunicorn 會自動讀取專案根目錄的 gunicorn.conf.py（不必改 Render 的啟動指令）。
# 原本是 1 個同步 worker：一個慢請求（例如抓資料）就會讓其他人排隊等待。
# 改成 1 個 worker + 12 個執行緒：排程器只會啟動一份，同時卻能處理多個請求。
# 注意（2026-11-29 機構級審查）：max_requests 刻意維持 0。只有 1 個 worker，自動回收會在盤中重啟
# 排程器、重跑開機工作並觸發「非預定重啟」告警；記憶體碎片改由每交易日 16:15 的計畫性重啟處理。
worker_class = "gthread"
workers = 1
threads = 12
timeout = 120
graceful_timeout = 30
keepalive = 5
backlog = 512          # 瞬間湧入時，先排隊而不是直接拒絕連線
max_requests = 0


def post_fork(server, worker):
    """12/31：執行緒之間換手的間隔由 5 毫秒改 0.5 毫秒。只有 1 顆處理器、1 個程序：背景計算不停時，網頁請求每讀一次
    資料庫都要排隊等換手。實測 4 條背景計算同時跑，頁面 95% 由約 160 毫秒降到約 40 毫秒；沒有背景計算時網頁吞吐不變。"""
    import sys
    sys.setswitchinterval(0.0005)


def worker_exit(server, worker):
    """12/27：worker 結束前先暫停排程。原本執行緒池已關、排程執行緒還在送工作，每次部署都會在錯誤日誌
    留下一串「cannot schedule new futures after shutdown」假錯誤。正在跑的工作不受影響，照常做完。"""
    import sys
    s = getattr(sys.modules.get("scheduled_jobs"), "scheduler", None)
    if s is not None and getattr(s, "running", False):
        s.pause()
    # 1/1：16:15 自我重啟時若有工作卡住，程序要等它做完才會結束，這段時間沒有人接請求（本機實測到 120 秒逾時才被換掉）。
    # 自我重啟前已經等過 45 秒，這裡最多再等 10 秒就直接結束，讓新的 worker 接手。一般部署不走這裡，照舊給 30 秒。
    if worker is not None and getattr(sys.modules.get("scheduled_jobs"), "_self_restart", False):
        import os
        import threading
        t = threading.Timer(10, os._exit, (0,))
        t.daemon = True
        t.start()
