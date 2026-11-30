"""t19 第三批：解析總時限（prefetch.RESOLVE_TIMEOUT）與 yt-dlp socket_timeout / retries。
執行：python -m unittest discover -s tests -p "test_t19_resolve_timeout.py"
"""
import os
import sys
import threading
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from musicbot import prefetch, ytdl  # noqa: E402
from musicbot.config import ydl_opts, ydl_opts_single  # noqa: E402

G = 4646
URL = "https://www.youtube.com/watch?v=TTTTTTTTTTT"


class Timeout(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        self.gate.set()
        prefetch.clear(G)
        prefetch._inflight.pop(URL, None)

    async def test_stuck_resolve_times_out_and_is_not_reused(self):
        self.gate = threading.Event()
        calls = []

        def stuck(u):
            calls.append(u)
            self.gate.wait(5)
            return {"url": "https://x/y", "duration": 1, "thumbnail": "", "title": "t"}
        with mock.patch.object(prefetch, "extract_stream", stuck), \
             mock.patch.object(prefetch, "RESOLVE_TIMEOUT", 0.2):
            with self.assertRaises(prefetch.ResolveTimeout) as cm:
                await prefetch.resolve(G, URL)
            self.assertIn("逾時", str(cm.exception))
            self.assertNotIn(URL, prefetch._inflight)       # 卡住的那個不再被共用
            with self.assertRaises(prefetch.ResolveTimeout):
                await prefetch.resolve(G, URL)
        self.assertEqual(len(calls), 2)                     # 第二次重新解析，不是等同一個卡住的

    async def test_fast_resolve_unaffected(self):
        self.gate = threading.Event()
        with mock.patch.object(prefetch, "extract_stream",
                               lambda u: {"url": "https://x/y", "duration": 1, "thumbnail": "", "title": "t"}):
            r = await prefetch.resolve(G, URL)
        self.assertEqual(r["url"], "https://x/y")


class Opts(unittest.TestCase):
    def test_socket_timeout_and_retries(self):
        for o in (ydl_opts, ydl_opts_single, ytdl.build_opts(ydl_opts_single)):
            self.assertEqual(o["socket_timeout"], 15)
            self.assertEqual(o["retries"], 2)
            self.assertEqual(o["extractor_retries"], 1)


if __name__ == "__main__":
    unittest.main()
