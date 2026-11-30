"""閒置記憶體量測（本機，不連 Discord）：照 main.py 的 import 順序載入整個機器人 + 真的 waitress 面板，
跑一輪「播歌期間」的工作量（yt-dlp 真的解析 YouTube、面板 / 靜態檔多執行緒請求），再看閒置時的 RSS。

用法（Linux / glibc）：
    python tools/mem_probe.py base     舊行為：不限制 arena（arena 上限設 8 = 1 核心伺服器的 glibc 預設）、不修剪
    python tools/mem_probe.py new      新行為：memtrim.configure()（arena 2）+ 閒置時 memtrim.trim()
    python tools/mem_probe.py arena    只限制 arena；trim = 只修剪（拆開看各自的效果）
可加 --songs N（預設 12 首）、--requests N（預設 3000）；--offline 不連 YouTube（只跑面板請求）。
資料寫到暫存資料夾（不碰專案 data/）。輸出每個階段的 RSS（MB）。
"""
import argparse
import os
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
ap = argparse.ArgumentParser()
ap.add_argument("variant", choices=["base", "arena", "trim", "new"])
ap.add_argument("--songs", type=int, default=12)
ap.add_argument("--requests", type=int, default=3000)
ap.add_argument("--offline", action="store_true")
args = ap.parse_args()

tmp = tempfile.mkdtemp(prefix="v6mem-")
os.environ.update(DISCORD_TOKEN="x", HISTORY_DB=os.path.join(tmp, "history.db"))
os.environ.pop("MALLOC_ARENA_MAX", None)

from musicbot import memtrim  # noqa: E402

if args.variant in ("new", "arena"):
    memtrim.configure()
else:
    lib = memtrim._glibc()
    if lib is not None:
        lib.mallopt(memtrim.M_ARENA_MAX, 8)      # 模擬 1 核心伺服器的 glibc 預設（8 × 核心數）


def mb():
    return (memtrim.rss_kb() or 0) / 1024


rows = []


def mark(name):
    rows.append((name, mb()))
    print(f"{name:28s} {rows[-1][1]:7.1f} MB", flush=True)


from musicbot.bot import client  # noqa: E402,F401
from musicbot import commands  # noqa: E402,F401
from musicbot import webapi, webserver, prefetch, webauth  # noqa: E402
webauth.SECRET_FILE = os.path.join(tmp, "panel_secret")
mark("import 完")

import socket  # noqa: E402
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
srv = webserver.create(webapi.flask_app, "127.0.0.1", port)
threading.Thread(target=srv.run, daemon=True).start()
base = f"http://127.0.0.1:{port}"
for _ in range(100):
    try:
        urllib.request.urlopen(base + "/login", timeout=2).read(); break
    except Exception:
        time.sleep(0.1)
mark("面板啟動")

IDS = ["jNQXAC9IVRw", "dQw4w9WgXcQ", "9bZkp7q19f0", "kJQP7kiw5Fk", "JGwWNGJdvx8", "RgKAFK5djSk",
       "OPf0YbXqDm0", "fJ9rUzIMcZQ", "hT_nvWreIhg", "CevxZvSJLk8", "60ItHLz5WEA", "YQHsXMglC9A",
       "09R8_2nJtjg", "pRpeEdMmmQ0", "lp-EO5I60KA", "2Vv-BfVoq4g"]
ok = 0
if not args.offline:
    with ThreadPoolExecutor(5) as ex:            # asyncio 預設執行緒池在 1 核心上是 5 條
        def one(v):
            try:
                return bool(prefetch.extract_stream(v).get("url"))
            except Exception as e:
                print("  解析失敗", v, str(e)[:80], flush=True)
                return False
        ok = sum(ex.map(one, [f"https://www.youtube.com/watch?v={IDS[i % len(IDS)]}" for i in range(args.songs)]))
    mark(f"解析 {ok}/{args.songs} 首後")

paths = ["/login", "/static/css/style.css", "/manifest.webmanifest", "/api/actions", "/api/ext/status", "/nope"]
cnt = [0]


def client_worker(n):
    for i in range(n):
        try:
            urllib.request.urlopen(base + paths[i % len(paths)], timeout=5).read()
        except Exception:
            pass
        cnt[0] += 1


ths = [threading.Thread(target=client_worker, args=(args.requests // 16,)) for _ in range(16)]
[t.start() for t in ths]; [t.join() for t in ths]
mark(f"面板 {cnt[0]} 個請求後")

import gc  # noqa: E402
time.sleep(1); gc.collect()
mark("閒置（gc 後）")
if args.variant in ("new", "trim"):
    freed = memtrim.trim()
    mark("閒置（memtrim.trim 後）")
print("RESULT", args.variant, " ".join(f"{n}={v:.1f}" for n, v in rows))
