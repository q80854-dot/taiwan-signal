"""F27 測試替身子程序（只供 tests/f27_probe_check.py）。與正式子程序共用 f27_child 的放行等待、放行驗證與 run()，
差別只在：放行驗證讀測試的控制目錄、把 www.twse.com.tw 解析到 127.0.0.1、改用測試埠，TLS 測試時用測試 CA
（仍走正式的 make_ctx：CERT_REQUIRED＋主機名驗證）；可注入「標頭交付失敗」與 DNS 延遲。"""
import sys, os, json, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import f27_child as C


def main():
    wd = sys.argv[1]
    go = C.wait_go()
    if go is None:
        C._atomic(os.path.join(wd, "never_released.json"), {"utc": time.time()})
        os._exit(0)
    token, cutoff = go
    t = json.load(open(os.path.join(wd, "job.json"), encoding="utf-8"))["test"]
    ent = C.authorized(token, ctl=t["ctl"])
    if not ent:
        C._atomic(os.path.join(wd, "unauthorized.json"), {"utc": time.time()})
        os._exit(0)
    C.TEST_DROP_HEAD = bool(t.get("drop_head"))
    C.TEST_FAIL_BODY_WRITE = bool(t.get("fail_body_write"))
    C.TEST_FAIL_BODY_CLOSE = bool(t.get("fail_body_close"))
    C.TEST_AFTER_TCP_DELAY = float(t.get("after_tcp_delay") or 0)
    C.TEST_SEND_DELAY = float(t.get("send_delay") or 0)
    C.TEST_AFTER_SEND_DELAY = float(t.get("after_send_delay") or 0)
    C.TEST_BODY_READ_DELAY = float(t.get("body_read_delay") or 0)
    C.TEST_TCP_LOG_DELAY = float(t.get("tcp_log_delay") or 0)
    C.TEST_AFTER_CUT = dict(t.get("after_cut") or {})
    C.TEST_ALLOW_LOOPBACK = not t.get("enforce_global")
    if t.get("force_no_outcome"):                      # 放行後不回報任何訊息即結束（模擬未授權或 run 之前失敗）
        os._exit(0)
    import socket as _sk, http.client as _hc
    def _obs(name, real):                              # 觀測實際呼叫（呼叫入口記錄，驗收用）
        def w(*a, **k):
            with open(os.path.join(wd, name), "a") as f:
                f.write("1\n")
            return real(*a, **k)
        return w
    _sk.socket.connect = _obs("connect_calls.log", _sk.socket.connect)
    _hc.HTTPConnection.getresponse = _obs("getresponse_calls.log", _hc.HTTPConnection.getresponse)
    _hc.HTTPResponse.read1 = _obs("read1_calls.log", _hc.HTTPResponse.read1)
    bad_files = [n for n, k in (("error.json", "fail_error_json"), ("head.json", "fail_head_json")) if t.get(k)]
    if t.get("silent_after_head"):                     # 交付 HEAD 後不再送任何管道訊息（自行正常結束）
        real_say4 = C._say; st4 = {"mute": False}
        def mute_after_head(line):
            if st4["mute"]:
                return
            real_say4(line)
            if line.startswith("HEAD "):
                st4["mute"] = True
        C._say = mute_after_head
    if t.get("skip_done_json"):                        # 不寫 done.json（無例外）但仍送 DONE
        real_at5 = C._atomic
        C._atomic = lambda path, obj: None if path.endswith("done.json") else real_at5(path, obj)
    if t.get("fail_dns_log"):                          # dns_calls.log 寫入失敗
        import builtins
        real_open = builtins.open
        def bad_open(f, *a, **k):
            if str(f).endswith("dns_calls.log"):
                raise OSError("測試注入：DNS 紀錄寫入失敗")
            return real_open(f, *a, **k)
        builtins.open = bad_open
    if bad_files:                                      # 指定的本機紀錄寫入失敗
        real_at0 = C._atomic
        def failing_at(path, obj):
            if any(path.endswith(n) for n in bad_files):
                raise OSError("測試注入：本機紀錄寫入失敗")
            return real_at0(path, obj)
        C._atomic = failing_at
    if t.get("bad_head"):                              # 送出結構無效的標頭行
        real_say = C._say
        C._say = lambda line: real_say("HEAD null" if line.startswith("HEAD ") else line)
    if t.get("nan_net"):                               # 送出非有限值的 NET
        real_say3 = C._say
        C._say = lambda line: real_say3("NET nan" if line.startswith("NET ") else line)
    if t.get("delay_after_say"):                       # NET 回報後延遲（驗證回報後延遲不影響節流）
        real_say2 = C._say
        def slow_say(line):
            real_say2(line)
            if line.startswith("NET "):
                time.sleep(float(t["delay_after_say"]))
        C._say = slow_say
    if t.get("linger_after_block"):                    # 送出 BLOCK 後滯留（不自行退出）
        real_at = C._atomic
        def lingering(path, obj):
            if path.endswith("done.json"):
                time.sleep(10)
            return real_at(path, obj)
        C._atomic = lingering
    if t.get("silent_pipe"):                           # 管道乾淨結束但未交付任何訊息（仍實際送出請求）
        C._say = lambda line: None
        sys.stdout.close()
    import socket, http.client
    real = socket.getaddrinfo

    def mapped(host, port, *a, **k):
        with open(os.path.join(wd, "resolver_start.log"), "a") as f:   # 底層解析實際開始時刻（驗收用）
            f.write(repr(time.monotonic()) + "\n")
        if t.get("dns_raise"):                         # 底層解析失敗（一般網路錯誤 → ERR io）
            raise OSError("測試注入：解析失敗")
        if t.get("dns_delay"):
            time.sleep(float(t["dns_delay"]))
        r = real("127.0.0.1" if host == C.HOST else host, port, *a, **k)
        if t.get("fake_addr") and host == C.HOST:        # 把第一個位址換成指定位址（驗證位址類型檢查；不會連線成功）
            af, st, pr, cn, sa = r[0]
            r = [(af, st, pr, cn, (t["fake_addr"], sa[1]))] + list(r)
        if t.get("multi_addr_dead") and host == C.HOST:  # 第一個位址不通（關閉的埠），第二個才是假伺服器
            af, st, pr, cn, sa = r[0]
            r = [(af, st, pr, cn, ("127.0.0.1", int(t["dead_port"])))] + list(r)
        return r
    socket.getaddrinfo = mapped

    def factory(timeout):
        if t.get("pre_dns_delay"):                     # 放行後、開始解析前的延遲（驗證節流以實際解析開始計）
            time.sleep(float(t["pre_dns_delay"]))
        if t.get("tls"):
            return http.client.HTTPSConnection(C.HOST, int(t["port"]), timeout=timeout,
                                               context=C.make_ctx(cafile=None if t.get("tls_no_cafile") else t["cafile"]))
        return http.client.HTTPConnection(C.HOST, int(t["port"]), timeout=timeout)
    C.run(wd, factory, ent.get("not_before_mono"), cutoff)


if __name__ == "__main__":
    main()
