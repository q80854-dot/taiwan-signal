"""櫃買中心連線的 SSL 設定（2026-11-16）。
Python 3.13 起預設開啟 VERIFY_X509_STRICT；櫃買網站憑證缺少 Subject Key Identifier 延伸欄位，嚴格模式會拒絕
（CERTIFICATE_VERIFY_FAILED: Missing Subject Key Identifier）。這裡只關掉這一項「嚴格格式」檢查，
憑證鏈、有效期限與網域名稱仍照常驗證（不是關閉 SSL 驗證）。import 本模組即對整個行程的 urllib 生效。"""
import ssl, urllib.request

CTX = ssl.create_default_context()
CTX.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=CTX)))
