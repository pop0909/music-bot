"""systemd watchdog（只在 systemd 設了 WatchdogSec 時啟用；Windows / 手動執行完全不做事）。

背景執行緒每 ~30 秒丟一個空協程給 Discord 事件迴圈：迴圈在 20 秒內跑完才送 WATCHDOG=1。
事件迴圈卡死（播放、指令、面板全部沒反應）超過 WatchdogSec（unit 設 300 秒，很寬）→ systemd 自動重啟。
啟動階段（事件迴圈還沒開始、正在連 Discord）前 STARTUP_GRACE 秒照常回報，不會被誤殺。
"""
import asyncio
import os
import socket
import threading
import time

from .config import log

STARTUP_GRACE = 600.0
_started = [False]
stats = {"pings": 0, "stalls": 0}


def _addr():
    a = os.getenv("NOTIFY_SOCKET") or ""
    if not a:
        return None
    if a.startswith("@"):
        a = "\0" + a[1:]
    return a


def notify(msg):
    """送一則 sd_notify 訊息；沒有 NOTIFY_SOCKET → False"""
    addr = _addr()
    if not addr or not hasattr(socket, "AF_UNIX"):
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(msg.encode("utf-8"), addr)
        return True
    except OSError as e:
        log.debug(f"[watchdog] sd_notify 失敗：{e!r}")
        return False


def watchdog_interval():
    """WATCHDOG_USEC 的 1/3（最多 30 秒）；沒設 / 不是給這個程序的 → None"""
    usec = os.getenv("WATCHDOG_USEC")
    pid = os.getenv("WATCHDOG_PID")
    if not usec or not _addr():
        return None
    if pid and pid.isdigit() and int(pid) != os.getpid():
        return None
    try:
        sec = int(usec) / 1e6
    except ValueError:
        return None
    if sec <= 0:
        return None
    return max(1.0, min(30.0, sec / 3))


def loop_alive(loop, timeout):
    """事件迴圈在 timeout 秒內能跑完一個空協程 → True"""
    try:
        fut = asyncio.run_coroutine_threadsafe(asyncio.sleep(0), loop)
        fut.result(timeout=timeout)
        return True
    except Exception:
        try:
            fut.cancel()
        except Exception:
            pass
        return False


def _run(get_loop, interval, t0, once=False):
    stalled = False
    while True:
        try:
            loop = get_loop()
        except Exception:
            loop = None
        ok = False
        if loop is not None and getattr(loop, "is_running", lambda: False)():
            wait = min(20.0, interval * 2)
            ok = loop_alive(loop, wait)
            if not ok and not stalled:
                stats["stalls"] += 1
                log.warning(f"[watchdog] Discord 事件迴圈超過 {wait:.0f} 秒沒有回應（持續卡住會由 systemd 重啟）")
            stalled = not ok
        elif time.monotonic() - t0 < STARTUP_GRACE:
            ok = True            # 還在啟動 / 連線 Discord
        if ok and notify("WATCHDOG=1"):
            stats["pings"] += 1
        if once:
            return ok
        time.sleep(interval)


def start(get_loop):
    """開始回報；沒啟用 watchdog → False（什麼都不做）"""
    interval = watchdog_interval()
    if interval is None or _started[0]:
        return False
    _started[0] = True
    log.info(f"[watchdog] systemd watchdog 已啟用：每 {interval:.0f} 秒回報一次")
    threading.Thread(target=_run, args=(get_loop, interval, time.monotonic()), name="sd-watchdog", daemon=True).start()
    return True
