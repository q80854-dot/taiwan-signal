"""F24C D0-b：data.gov.tw 單次 TLS 交握診斷（docs/research/F24C_D0B_SCOPE_20261118.md）。
- 最多 1 次 TCP connect()：DNS 解析 1 次、只取第 1 個位址、只呼叫 1 次 connect()，失敗不換位址、不重試；驗證保持開啟（CERT_REQUIRED＋主機名稱驗證，datagov_guard.tls_context）；不送任何 HTTP 位元組。
- 一次性核准 F24C_D0B：跨程序請求鎖內認領（核對範圍文件雜湊、未消耗、時間），連線前標為已消耗。
- 連線階段 DNS／被拒／逾時 → 記錄、不重試、停止本程式；其他連線錯誤或 TLS 失敗 → 記錄診斷並寫停止紀錄；成功 → 記錄憑證鏈並立即關閉。
- 預設不連網：須加 --execute。正式入口不接受參數；測試掛鉤未復原即拒絕。
用法：python f24c_d0b_tls_probe.py            （只檢查核准狀態）
      python f24c_d0b_tls_probe.py --execute  （執行一次）"""
import os, sys, ssl, json, socket, hashlib, platform, datetime, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths, datagov_guard as G

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SCOPE_DOC = os.path.join(REPO, "docs", "research", "F24C_D0B_SCOPE_20261118.md")
EXPECTED_SHA = "4786741cb05ae5ef970e5e34391b6b3a1ef72fd9250e690c4965b54165fe5396"   # F24C_D0B_SCOPE_20261118.md 第 2 版（Codex D0-b 第 2 輪判定可執行）LF 正規化
APPROVAL_ID = "F24C_D0B"
APPROVAL_PATH = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "taiwan-signal", "_approvals", "f24c_d0b.json")
OUT_ROOT = os.path.join(paths.DATA, "datagov", "d0b")
MAX_DAYS = 7
_getaddrinfo = socket.getaddrinfo   # 測試掛鉤：正式執行必須是 socket.getaddrinfo


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def scope_sha(path=SCOPE_DOC):
    return hashlib.sha256(open(path, "rb").read().replace(b"\r\n", b"\n")).hexdigest()


def _write_json_atomic(p, obj):
    tmp = p + f".{os.getpid()}.part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, p)
    if json.load(open(p, encoding="utf-8")) != json.loads(json.dumps(obj, ensure_ascii=False)):   # tuple→list 正規化後比對
        raise OSError(f"寫入後核對不符：{p}")


def load_approval(approval_path, scope_doc, expected_sha, now=None):
    now = now or _now()
    if not os.path.exists(approval_path):
        raise G.Stop(f"找不到核准紀錄（{approval_path}），不連線")
    try:
        a = json.load(open(approval_path, encoding="utf-8"))
    except Exception as e:
        raise G.Stop(f"核准紀錄無法讀取（{type(e).__name__}）")
    if a.get("approval_id") != APPROVAL_ID:
        raise G.Stop(f"核准紀錄識別碼不符：{a.get('approval_id')!r}")
    sha = scope_sha(scope_doc)
    if sha != expected_sha or a.get("scope_sha256_lf") != expected_sha:
        raise G.Stop(f"範圍文件雜湊不符（文件 {sha}，核准 {a.get('scope_sha256_lf')}，程式 {expected_sha}），不連線")
    if a.get("consumed") is not False:
        raise G.Stop(f"核准狀態不是「未消耗」（consumed={a.get('consumed')!r}），不得執行")
    if a.get("max_connections") != 1 or a.get("host") != G.ALLOWED_HOST:
        raise G.Stop("核准紀錄的連線次數或主機與程式不符")
    try:
        appr = datetime.datetime.fromisoformat(a["approved_utc"]); exp = datetime.datetime.fromisoformat(a["expires_utc"])
    except Exception:
        raise G.Stop("核准紀錄時間欄位無法解析")
    if appr.tzinfo is None or exp.tzinfo is None:
        raise G.Stop("核准紀錄時間缺少時區")
    if appr > now:
        raise G.Stop("核准時間在未來")
    if not appr < exp or exp - appr > datetime.timedelta(days=MAX_DAYS):
        raise G.Stop("核准有效期不合（須 approved < expires 且 ≤ 7 日）")
    if now >= exp:
        raise G.Stop("核准已逾期")
    if len((a.get("user_confirmation") or "").strip()) < 5:
        raise G.Stop("核准紀錄缺少使用者確認出處")
    return a


def _decode_der(der, tmpdir):
    """DER → ssl 內建解碼（getpeercert 同格式）。解碼失敗只回傳空字典（DER 與指紋仍保存，可事後離線解析）。"""
    p = os.path.join(tmpdir, f".decode_{os.getpid()}_{os.urandom(4).hex()}.pem")
    try:
        with open(p, "w", encoding="ascii") as f:
            f.write(ssl.DER_cert_to_PEM_cert(der))
        return ssl._ssl._test_decode_cert(p)
    except Exception:
        return {}
    finally:
        try:
            os.remove(p)
        except OSError:
            pass


def _cert_info(c, tmpdir):
    """get_verified_chain() 的元素（Python 3.13+ 為 DER bytes；舊版為 Certificate 物件）→ (DER, 摘要)。"""
    if isinstance(c, (bytes, bytearray)):
        der = bytes(c); info = _decode_der(der, tmpdir)
    else:
        der = c.public_bytes(ssl._ssl.ENCODING_DER) if hasattr(c, "public_bytes") else None
        info = c.get_info() if hasattr(c, "get_info") else {}
    flat = lambda rdns: ", ".join("=".join(x) for rdn in (rdns or ()) for x in rdn)
    return der, {"subject": flat(info.get("subject")), "issuer": flat(info.get("issuer")), "notBefore": info.get("notBefore"),
                 "notAfter": info.get("notAfter"), "serialNumber": info.get("serialNumber"),
                 "sha256": hashlib.sha256(der).hexdigest() if der else None}


def _run_impl(approval_path, scope_doc, out_root, expected_sha):
    result = {"approval_id": APPROVAL_ID, "scope_sha256_lf": expected_sha, "python": sys.version, "platform": platform.platform(),
              "openssl": ssl.OPENSSL_VERSION, "host": G.ALLOWED_HOST, "port": 443, "http_bytes_sent": 0}
    with G.request_lock():
        G.check()
        G.preflight()
        a = load_approval(approval_path, scope_doc, expected_sha)
        if os.path.exists(out_root):
            raise G.Stop(f"輸出目錄已存在（{out_root}），不覆寫")
        token = f"{os.getpid()}_{os.urandom(8).hex()}"
        b = dict(a); b.update(consumed=True, consumed_utc=_now().isoformat(), claim_token=token, claimed_pid=os.getpid())
        try:
            _write_json_atomic(approval_path, b)
        except Exception as e:
            raise G.Stop(f"無法把核准標為已消耗（{type(e).__name__}），不連線")
        try:
            os.makedirs(os.path.join(out_root, "chain"), exist_ok=False)
            _write_json_atomic(os.path.join(out_root, "ledger.json"), {"max_connections": 1, "connections": 1, "claim_token": token})
        except Exception as e:
            raise G.Stop(f"核准已消耗，但輸出目錄或計數帳建立失敗（{type(e).__name__}），不連線")
        result["claim_token"] = token
        res_path = os.path.join(out_root, "result.json")

        def save(outcome, **kw):
            result.update(outcome=outcome, finished_utc=_now().isoformat(), **kw)
            _write_json_atomic(res_path, result)

        host, port = (G._TARGET or (G.ALLOWED_HOST, 443))
        ctx = G.tls_context()
        result.update(verify_flags=int(ctx.verify_flags), verify_x509_strict=bool(ctx.verify_flags & getattr(ssl, "VERIFY_X509_STRICT", 0)),
                      verify_mode=int(ctx.verify_mode), check_hostname=ctx.check_hostname, started_utc=_now().isoformat())
        url0 = f"https://{G.ALLOWED_HOST}/"

        def save_then_trip(reason, outcome, **kw):
            """先盡力保存診斷；保存失敗也一定寫停止紀錄（原因附上保存失敗資訊）。"""
            err = None
            try:
                save(outcome, **kw)
            except BaseException as e:
                err = f"{type(e).__name__}: {e}"
            G.trip(reason + (f"（診斷保存失敗：{err}）" if err else ""), url0)

        # A. 連線：DNS 解析 1 次 → 只取第 1 個位址 → 只呼叫 1 次 connect()；失敗不換位址、不重試
        try:
            infos = _getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except socket.gaierror as e:
            save("temp_failure", phase="A_dns", error={"type": type(e).__name__, "str": str(e)})
            raise G.Stop(f"DNS 解析失敗（{type(e).__name__}），不重試")
        except Exception as e:
            save_then_trip(f"狀態未知：DNS 階段無法歸類的失敗（{type(e).__name__}）", "blocked", phase="A_dns",
                           error={"type": type(e).__name__, "str": str(e)})
        if not infos:
            save_then_trip("狀態未知：DNS 未回傳任何位址", "blocked", phase="A_dns")
        fam, styp, proto, _cn, addr = infos[0]
        result["address_used"] = list(addr)[:2]; result["addresses_returned"] = len(infos)
        sock = None
        try:
            sock = socket.socket(fam, styp, proto)
            sock.settimeout(G.CONNECT_TIMEOUT)
            sock.connect(addr)
        except (ConnectionRefusedError, TimeoutError, socket.timeout) as e:
            if sock is not None:
                sock.close()
            save("temp_failure", phase="A_connect", error={"type": type(e).__name__, "str": str(e)})
            raise G.Stop(f"連線階段失敗（{type(e).__name__}），不重試、不換位址")
        except Exception as e:
            if sock is not None:
                sock.close()
            save_then_trip(f"狀態未知：連線階段無法歸類的失敗（{type(e).__name__}）", "blocked", phase="A_connect",
                           error={"type": type(e).__name__, "str": str(e)})
        # B. TLS 交握（驗證開啟）；不送任何 HTTP 位元組
        try:
            try:
                ss = ctx.wrap_socket(sock, server_hostname=G.ALLOWED_HOST)
            except Exception as e:
                te = G.tls_error_info(e, ctx)
                save_then_trip(G.tls_reason(te), "tls_failed", phase="B_tls", tls_error=te)
            try:
                chain, chain_err = [], None
                try:
                    for i, c in enumerate(ss.get_verified_chain() or []):
                        der, inf = _cert_info(c, out_root)
                        if der:
                            name = f"{i:02d}_{inf['sha256'][:12]}.der"
                            with open(os.path.join(out_root, "chain", name), "wb") as f:
                                f.write(der); f.flush(); os.fsync(f.fileno())
                            inf["saved_as"] = "chain/" + name
                        chain.append(inf)
                except Exception as e:
                    chain_err = f"{type(e).__name__}: {e}"
                if chain_err:
                    outcome = "tls_ok_chain_save_failed"
                elif not chain:
                    outcome = "tls_ok_chain_empty"
                else:
                    outcome = "tls_ok"
                try:
                    peer = ss.getpeercert()
                except Exception:
                    peer = None
                save(outcome, phase="B_tls", tls_version=ss.version(), cipher=ss.cipher(), verified_chain=chain,
                     chain_error=chain_err, peer_leaf=peer)
            finally:
                ss.close()
        finally:
            try:
                sock.close()
            except Exception:
                pass
    return 0


def run():
    """正式入口：固定路徑；測試掛鉤未復原一律拒絕。"""
    if (G._TARGET is not None or G._TLS is not True or G._create_connection is not socket.create_connection
            or G._ctx_factory is not ssl.create_default_context or _getaddrinfo is not socket.getaddrinfo):
        raise G.Stop("守門測試掛鉤未復原，拒絕正式執行")
    return _run_impl(APPROVAL_PATH, SCOPE_DOC, OUT_ROOT, EXPECTED_SHA)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true", help="實際連線一次（會消耗核准）")
    args = ap.parse_args()
    if not args.execute:
        a = load_approval(APPROVAL_PATH, SCOPE_DOC, EXPECTED_SHA)
        print("核准紀錄有效、範圍文件雜湊相符；未加 --execute，不連線。到期：", a["expires_utc"])
        return 0
    return run()


if __name__ == "__main__":
    G.main_wrapper(main)
