"""CI 乾淨環境才會出現的兩個問題（剛開機的 runner、較新的 Python asyncio）"""
import asyncio
import logging
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from musicbot import prefetch, webapi  # noqa: E402


def rec(msg):
    return logging.LogRecord("waitress", logging.INFO, __file__, 1, msg, None, None)


class FreshBootFilterTest(unittest.TestCase):
    def test_first_hint_right_after_boot(self):
        f = webapi._ForeignRequestFilter(5000)
        with mock.patch.object(webapi.time, "monotonic", lambda: 42.0):   # 開機才 42 秒
            with self.assertLogs("musicbot", level="WARNING") as logs:
                self.assertFalse(f.filter(rec('"POST / HTTP/1.1" 405 -')))
        self.assertEqual(len(logs.output), 1)


class DoneInflightTest(unittest.IsolatedAsyncioTestCase):
    async def test_done_future_not_shared(self):
        url = "https://www.youtube.com/watch?v=DDDDDDDDDDD"
        stale = asyncio.get_running_loop().create_future()
        stale.set_result({"url": "old"})
        prefetch._inflight[url] = stale          # 完成了但還留在共用表（callback 還沒跑）
        self.addCleanup(prefetch._inflight.pop, url, None)
        with mock.patch.object(prefetch, "extract_stream", lambda u: {"url": "new"}):
            fut, shared = prefetch._shared_resolve(url)
            self.assertFalse(shared)
            self.assertIsNot(fut, stale)
            self.assertEqual((await fut)["url"], "new")


if __name__ == "__main__":
    unittest.main()
