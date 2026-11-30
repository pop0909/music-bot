"""閒置記憶體：限制 glibc malloc arena 數量 + 閒置時把用不到的記憶體還給系統（Linux / glibc 才有作用）

2026-11-30 在伺服器（1 核心、Python 3.14、glibc 2.43）上用 /proc/<pid>/smaps 量正在跑的機器人：
RSS 約 100 MB，其中 [heap] 13 MB + 8 個執行緒 malloc arena 共約 28 MB（RSS）。
glibc 預設每核心最多 8 個 arena：waitress 24 條、yt-dlp 解析（asyncio 預設執行緒池）、歷史紀錄 DB 等
執行緒各自 malloc 時會陸續開新 arena；播放 / 解析時用過、後來 free 掉的區塊留在各 arena 裡不會還給系統，
閒置時 RSS 也降不下來。

做法（行為不變，只影響記憶體配置器）：
1. configure()：程式一開始（還沒開任何執行緒之前）呼叫 mallopt(M_ARENA_MAX, 2)，最多 2 個 arena。
   這台只有 1 核心，同時真的在跑 Python 的只有 1 條執行緒（GIL），arena 多了只是浪費；2 個仍保留一點並行。
   .env 可設 MEM_ARENA_MAX=數字（0 / off = 不限制，用 glibc 預設）；systemd 已設 MALLOC_ARENA_MAX 時尊重它。
2. trim()：gc.collect() + malloc_trim(0)：把所有 arena 中間整頁空著的記憶體用 madvise 還給系統。
   只在「完全閒置」時做（沒有任何語音連線 = 沒在播歌，idlesleep.all_asleep()），每次幾毫秒～幾十毫秒，
   而且在背景執行緒跑（ctypes 呼叫期間會放開 GIL），不會影響播放或面板。
   進入閒置後第一次檢查就做一次，之後閒置期間每 TRIM_EVERY 秒最多一次（面板 / 擴充功能的請求也會配置記憶體）。
Windows / macOS / musl：找不到這兩個函式 → 全部變成 no-op。
"""
import asyncio
import ctypes
import gc
import os
import sys
import time

from .config import log

M_ARENA_MAX = -8             # glibc malloc.h
DEFAULT_ARENA_MAX = 2
CHECK_INTERVAL = 60          # 每分鐘看一次是否閒置
TRIM_EVERY = 10 * 60         # 閒置期間最多每 10 分鐘修剪一次

_libc = [None, False]        # [CDLL, 已嘗試載入]
_state = {"arena_max": None, "last_trim": 0.0, "was_idle": False, "trims": 0, "last_freed_kb": None}
_task = [None]


def _glibc():
    """glibc 的 CDLL（要有 mallopt 與 malloc_trim）；不是 glibc → None"""
    if _libc[1]:
        return _libc[0]
    _libc[1] = True
    if not sys.platform.startswith("linux"):
        return None
    try:
        lib = ctypes.CDLL(None)
        lib.gnu_get_libc_version          # musl 沒有 → AttributeError
        lib.mallopt.argtypes = [ctypes.c_int, ctypes.c_int]
        lib.mallopt.restype = ctypes.c_int
        lib.malloc_trim.argtypes = [ctypes.c_size_t]
        lib.malloc_trim.restype = ctypes.c_int
        _libc[0] = lib
    except (OSError, AttributeError):
        _libc[0] = None
    return _libc[0]


def _wanted_arena_max():
    raw = (os.getenv("MEM_ARENA_MAX") or "").strip().lower()
    if raw in ("0", "off", "no", "false"):
        return None
    if raw:
        try:
            n = int(raw)
            return n if n > 0 else None
        except ValueError:
            log.warning(f"[記憶體] MEM_ARENA_MAX={raw!r} 不是數字，改用預設 {DEFAULT_ARENA_MAX}")
    return DEFAULT_ARENA_MAX


def configure():
    """程式一開始呼叫（越早越好，要在開執行緒之前）。回傳設定的 arena 上限；沒設定 → None"""
    if (os.getenv("MALLOC_ARENA_MAX") or "").strip():
        _state["arena_max"] = "env"           # glibc 啟動時已經照環境變數設好了
        return None
    n = _wanted_arena_max()
    lib = _glibc()
    if not n or lib is None:
        return None
    try:
        if lib.mallopt(M_ARENA_MAX, n) == 1:
            _state["arena_max"] = n
            return n
    except Exception as e:
        log.warning(f"[記憶體] mallopt 失敗：{e!r}")
    return None


def rss_kb():
    """目前行程的 RSS（kB）；讀不到 → None"""
    try:
        with open("/proc/self/status", encoding="ascii") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def trim():
    """gc + malloc_trim(0)；回傳釋放了多少 kB RSS（不是 glibc / 讀不到 → None）。可在任何執行緒呼叫"""
    before = rss_kb()
    gc.collect()
    lib = _glibc()
    if lib is not None:
        try:
            lib.malloc_trim(0)
        except Exception as e:
            log.warning(f"[記憶體] malloc_trim 失敗：{e!r}")
            return None
    after = rss_kb()
    _state["last_trim"] = time.time()
    _state["trims"] += 1
    freed = (before - after) if before is not None and after is not None else None
    _state["last_freed_kb"] = freed
    return freed


def due(idle, now=None):
    """這次檢查要不要修剪：剛進入閒置 → 要；持續閒置 → 距上次 TRIM_EVERY 秒以上才要；在播 → 不要"""
    now = time.time() if now is None else now
    was = _state["was_idle"]
    _state["was_idle"] = bool(idle)
    if not idle:
        return False
    return (not was) or now - _state["last_trim"] >= TRIM_EVERY


def _idle():
    try:
        from . import idlesleep
        return idlesleep.all_asleep()
    except Exception:
        return False


async def check_once(now=None):
    if not due(_idle(), now):
        return None
    freed = await asyncio.get_running_loop().run_in_executor(None, trim)
    if freed is not None and freed >= 1024:
        log.info(f"[記憶體] 閒置修剪：還給系統 {freed / 1024:.1f} MB（RSS {(rss_kb() or 0) / 1024:.1f} MB）")
    return freed


async def _loop():
    while True:
        try:
            await asyncio.sleep(CHECK_INTERVAL)
            await check_once()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning(f"[記憶體] 閒置修剪失敗：{e!r}")


def start():
    t = _task[0]
    if t is None or t.done():
        _task[0] = asyncio.get_running_loop().create_task(_loop())


def status():
    return {"arena_max": _state["arena_max"], "trims": _state["trims"], "last_freed_kb": _state["last_freed_kb"],
            "rss_kb": rss_kb()}
