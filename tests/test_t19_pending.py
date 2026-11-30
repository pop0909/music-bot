"""t19 第三批：網頁操作超過 15 秒 → 回「處理中」（202），背景繼續做完、不取消；批次加歌依網址去重（重送不會整批重複）。
執行：python -m unittest discover -s tests -p "test_t19_pending.py"
"""
import asyncio
import os
import sys
import threading
import types
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from musicbot import webcore, webapi, state  # noqa: E402
import musicbot.webapi_queue  # noqa: E402,F401
webapi.flask_app.config["LOGIN_DISABLED"] = True

G = 5757
U = "https://www.youtube.com/watch?v=%011d"


class LoopThread:
    def __enter__(self):
        self.loop = asyncio.new_event_loop()
        self.t = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.t.start()
        self.p = mock.patch.object(webcore, "client", types.SimpleNamespace(loop=self.loop))
        self.p.start()
        return self.loop

    def __exit__(self, *a):
        self.p.stop()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.t.join(2)
        self.loop.close()


class RunAsync(unittest.TestCase):
    def test_timeout_returns_pending_and_finishes_in_background(self):
        done = threading.Event()

        async def slow():
            await asyncio.sleep(0.3)
            done.set()
            return {"ok": 1}
        with LoopThread():
            r = webcore.run_async(slow(), timeout=0.05)
            self.assertTrue(webcore.is_pending(r))
            self.assertFalse(r)                      # 舊呼叫端照舊當成「沒有結果」
            self.assertTrue(done.wait(2))           # 沒被取消，背景做完

    def test_normal_result(self):
        async def fast():
            return 5
        with LoopThread():
            self.assertEqual(webcore.run_async(fast()), 5)

    def test_error_logged_with_name(self):
        async def boom():
            raise ValueError("x")
        with LoopThread(), self.assertLogs("musicbot", "ERROR") as cm:
            self.assertIsNone(webcore.run_async(boom()))
        self.assertIn("boom", cm.output[0])
        self.assertIn("ValueError", cm.output[0])


class Endpoints(unittest.TestCase):
    def setUp(self):
        self.c = webapi.flask_app.test_client()

    def test_add_pending_202(self):
        with mock.patch.object(webapi, "run_async", lambda coro, timeout=None: (coro.close(), webcore.PENDING)[1]):
            r = self.c.post("/api/queue/add", json={"guild_id": str(G), "url": U % 1, "title": "t"})
        self.assertEqual(r.status_code, 202)
        self.assertEqual(r.get_json()["status"], "pending")
        self.assertIn("處理中", r.get_json()["message"])

    def test_restore_pending_202(self):
        with mock.patch.object(webapi, "run_async", lambda coro, timeout=None: (coro.close(), webcore.PENDING)[1]):
            r = self.c.post("/api/restore", json={"guild_id": str(G)})
        self.assertEqual(r.status_code, 202)
        self.assertEqual(r.get_json()["status"], "pending")


class BatchDedupe(unittest.IsolatedAsyncioTestCase):
    async def test_batch_skips_existing_and_repeats(self):
        state.queues[G] = [(U % 1, "a")]
        stats = {}
        with mock.patch.object(webcore._prefetch, "ensure", lambda g: None):
            n = await webcore.web_add_to_queue_batch(G, [{"url": U % 1, "title": "a"}, {"url": U % 2, "title": "b"},
                                                         {"url": U % 2, "title": "b"}], stats=stats)
            again = await webcore.web_add_to_queue_batch(G, [{"url": U % 2, "title": "b"}], stats={})
        self.assertEqual(n, 1)
        self.assertEqual(again, 0)
        self.assertEqual(stats["duplicate_skipped"], 2)
        self.assertEqual([u for u, _ in state.queues[G]], [U % 1, U % 2])
        state.queues.pop(G, None)


class Frontend(unittest.TestCase):
    def test_js_handles_pending(self):
        root = os.path.join(os.path.dirname(__file__), "..", "static", "js", "app")
        for f in ("01-core.js", "10-panels.js", "07-tabs-init.js"):
            with open(os.path.join(root, f), encoding="utf-8") as fh:
                self.assertIn("status === 'pending'", fh.read(), f)


if __name__ == "__main__":
    unittest.main()
