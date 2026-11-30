"""t19：預先解析完先暖串流網址（把新網址的冷啟動 403 在背景等完）。不連外網：urlopen 全部換成假的。
執行：python -m unittest discover -s tests -p "test_t19_warmurl.py"
"""
import asyncio
import io
import os
import sys
import time
import unittest
import urllib.error
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from musicbot import rangeproxy, prefetch  # noqa: E402


def gv(age=0.5):
    exp = int(time.time() - age + rangeproxy.URL_LIFETIME)
    return f"https://rr1.googlevideo.com/videoplayback?expire={exp}&clen=500000&id=x"


class Resp(io.BytesIO):
    status = 206

    def __enter__(self): return self
    def __exit__(self, *a): return False


class WarmUrl(unittest.TestCase):
    def test_cold_403_then_ok(self):
        calls = []

        def fake(req, timeout=None):
            calls.append(req.get_header("Range"))
            if len(calls) <= 2:
                raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
            return Resp(b"x" * 1000)
        with mock.patch.object(rangeproxy.urllib.request, "urlopen", fake):
            ok = rangeproxy.warm_url(gv(), sleep=lambda s: None)
        self.assertTrue(ok)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0], f"bytes=0-{rangeproxy.WARM_BYTES - 1}")

    def test_old_url_403_gives_up(self):
        def fake(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
        with mock.patch.object(rangeproxy.urllib.request, "urlopen", fake) as m:
            ok = rangeproxy.warm_url(gv(age=600), sleep=lambda s: None)
        self.assertFalse(ok)

    def test_not_googlevideo_skipped(self):
        with mock.patch.object(rangeproxy.urllib.request, "urlopen", mock.Mock(side_effect=AssertionError)):
            self.assertFalse(rangeproxy.warm_url("https://example.com/a.webm"))
            self.assertFalse(rangeproxy.warm_url("https://rr1.googlevideo.com/videoplayback?expire=1"))  # 沒有 clen


class PrefetchHook(unittest.IsolatedAsyncioTestCase):
    async def test_warm_after_prefetch(self):
        G = 4545
        url = gv()
        done = []
        with mock.patch.object(prefetch, "extract_stream", lambda u: {"url": url, "duration": 100, "thumbnail": "", "title": "t"}), \
             mock.patch.object(rangeproxy, "warm_url", lambda u, headers=None: done.append(u)):
            await prefetch._prefetch_url(G, "https://www.youtube.com/watch?v=WWWWWWWWWWW", prefetch._gen.get(G, 0))
            for _ in range(50):
                if done:
                    break
                await asyncio.sleep(0.01)
        prefetch.clear(G)
        self.assertEqual(done, [url])


if __name__ == "__main__":
    unittest.main()
