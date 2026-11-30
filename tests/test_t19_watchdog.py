"""t19 第三批：systemd watchdog（musicbot/sdnotify.py）。只在有 NOTIFY_SOCKET + WATCHDOG_USEC 時才動。
執行：python -m unittest discover -s tests -p "test_t19_watchdog.py"
"""
import asyncio
import os
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from musicbot import sdnotify  # noqa: E402


class Disabled(unittest.TestCase):
    def test_noop_without_systemd(self):
        with mock.patch.dict(os.environ, {"NOTIFY_SOCKET": "", "WATCHDOG_USEC": ""}):
            self.assertIsNone(sdnotify.watchdog_interval())
            self.assertFalse(sdnotify.notify("WATCHDOG=1"))
            self.assertFalse(sdnotify.start(lambda: None))

    def test_other_pid_ignored(self):
        with mock.patch.dict(os.environ, {"NOTIFY_SOCKET": "/x", "WATCHDOG_USEC": "300000000",
                                          "WATCHDOG_PID": str(os.getpid() + 1)}):
            self.assertIsNone(sdnotify.watchdog_interval())

    def test_interval(self):
        with mock.patch.dict(os.environ, {"NOTIFY_SOCKET": "/x", "WATCHDOG_USEC": "300000000", "WATCHDOG_PID": ""}):
            self.assertEqual(sdnotify.watchdog_interval(), 30.0)
        with mock.patch.dict(os.environ, {"NOTIFY_SOCKET": "/x", "WATCHDOG_USEC": "6000000", "WATCHDOG_PID": ""}):
            self.assertEqual(sdnotify.watchdog_interval(), 2.0)


@unittest.skipUnless(hasattr(socket, "AF_UNIX") and os.name == "posix", "需要 Unix socket")
class Pings(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.path = os.path.join(self.d, "notify")
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.srv.bind(self.path)
        self.srv.settimeout(2)
        self.env = mock.patch.dict(os.environ, {"NOTIFY_SOCKET": self.path, "WATCHDOG_USEC": "3000000", "WATCHDOG_PID": ""})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.srv.close()

    def test_alive_loop_pings(self):
        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever, daemon=True); t.start()
        try:
            self.assertTrue(sdnotify._run(lambda: loop, 1.0, 0, once=True))
            self.assertEqual(self.srv.recv(64), b"WATCHDOG=1")
        finally:
            loop.call_soon_threadsafe(loop.stop); t.join(2); loop.close()

    def test_stuck_loop_no_ping(self):
        loop = asyncio.new_event_loop()
        gate = threading.Event()
        loop.call_soon(gate.wait)                 # 事件迴圈卡住
        t = threading.Thread(target=loop.run_forever, daemon=True); t.start()
        try:
            self.assertFalse(sdnotify._run(lambda: loop, 0.2, 0, once=True))
            self.srv.settimeout(0.2)
            with self.assertRaises(socket.timeout):
                self.srv.recv(64)
        finally:
            gate.set()
            import time
            time.sleep(0.1)                       # 讓排隊的空協程跑完再關
            loop.call_soon_threadsafe(loop.stop); t.join(2); loop.close()

    def test_startup_grace(self):
        import time
        self.assertTrue(sdnotify._run(lambda: None, 1.0, time.monotonic(), once=True))     # 還沒有事件迴圈：照常回報
        self.assertEqual(self.srv.recv(64), b"WATCHDOG=1")
        self.assertFalse(sdnotify._run(lambda: None, 1.0, time.monotonic() - sdnotify.STARTUP_GRACE - 1, once=True))

    def test_discord_missing_loop_sentinel(self):
        import discord
        c = discord.Client(intents=discord.Intents.default())
        import time
        self.assertTrue(sdnotify._run(lambda: getattr(c, "loop", None), 1.0, time.monotonic(), once=True))


class UnitFile(unittest.TestCase):
    def test_service_has_watchdog(self):
        with open(os.path.join(ROOT, "deploy", "systemd", "musicbot.service.in"), encoding="utf-8") as f:
            s = f.read()
        self.assertIn("WatchdogSec=300", s)
        self.assertIn("NotifyAccess=main", s)
        with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as f:
            self.assertIn("sdnotify.start(", f.read())


if __name__ == "__main__":
    unittest.main()
