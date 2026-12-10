"""單元測試專用：斷開對外網路、把會寫檔的資料路徑導到暫存資料夾。
只在跑單元測試時由 config 啟用：python -m unittest / pytest、直接執行 tests/test_*.py、
DISCORD_TOKEN == "test-dummy" 或 MUSICBOT_OFFLINE_TESTS=1（設 0 可強制關閉）。
正式環境是 python main.py 啟動 → 完全不受影響。

- 連線只允許 127.0.0.1 / ::1 / localhost（測試自己起的假伺服器）；其他一律 OSError（yt-dlp 立刻失敗、不會真的去打 YouTube）
- DNS 查非本機名稱一律 gaierror（不會卡在 DNS 逾時）
- 休眠佇列檔（data/sleep_saved.json）、音量存檔（data/volumes.json）導到暫存資料夾，測試之間不會互相讀到、也不會寫進專案的 data/
"""
import atexit
import os
import shutil
import socket
import tempfile

_LOCAL = {"127.0.0.1", "::1", "localhost", "0.0.0.0", ""}
_installed = [False]
blocked = []          # 被擋下的目的地（除錯用）


def _host_of(address):
    if isinstance(address, tuple) and address:
        return str(address[0])
    return None       # AF_UNIX 等


def _is_local(host):
    if host is None:
        return True
    h = host.strip("[]").lower()
    return h in _LOCAL or h.startswith("127.")


def install():
    if _installed[0]:
        return
    _installed[0] = True
    tmp = tempfile.mkdtemp(prefix="musicbot-test-")
    atexit.register(shutil.rmtree, tmp, True)
    os.environ.setdefault("MUSICBOT_SLEEP_FILE", os.path.join(tmp, "sleep_saved.json"))
    os.environ.setdefault("MUSICBOT_VOLUME_FILE", os.path.join(tmp, "volumes.json"))

    orig_connect = socket.socket.connect
    orig_connect_ex = socket.socket.connect_ex
    orig_gai = socket.getaddrinfo

    def connect(self, address):
        if not _is_local(_host_of(address)):
            blocked.append(address)
            raise OSError(f"[testguard] 單元測試不連外網：{address!r}")
        return orig_connect(self, address)

    def connect_ex(self, address):
        if not _is_local(_host_of(address)):
            blocked.append(address)
            return 111       # ECONNREFUSED
        return orig_connect_ex(self, address)

    def getaddrinfo(host, *a, **kw):
        if isinstance(host, bytes):
            host = host.decode("ascii", "ignore")
        if host is not None and not _is_local(host):
            blocked.append(host)
            raise socket.gaierror(socket.EAI_NONAME, f"[testguard] 單元測試不查外部 DNS：{host}")
        return orig_gai(host, *a, **kw)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.getaddrinfo = getaddrinfo


def _running_tests():
    """python -m unittest / pytest，或直接執行 tests/ 底下的檔案"""
    import sys
    main = sys.modules.get("__main__")
    spec = getattr(main, "__spec__", None)
    name = getattr(spec, "name", "") or ""
    if name.split(".")[0] in ("unittest", "pytest"):
        return True
    f = os.path.abspath(getattr(main, "__file__", "") or "")
    return os.path.basename(os.path.dirname(f)) == "tests" and os.path.basename(f).startswith("test_")


def enabled_by_env():
    # 不能只看 token：環境變數裡已經有 DISCORD_TOKEN 時，測試的 setdefault("test-dummy") 不會生效
    if os.getenv("MUSICBOT_OFFLINE_TESTS") == "0":
        return False
    return (os.getenv("DISCORD_TOKEN") == "test-dummy" or os.getenv("MUSICBOT_OFFLINE_TESTS") == "1"
            or _running_tests())
