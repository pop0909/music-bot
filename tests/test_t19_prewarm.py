"""t19 第二批：開播時等進行中的預熱（不重開 FFmpeg）、跳轉到接近結尾立刻預熱、LEAD 12 秒。
執行：python -m unittest discover -s tests -p "test_t19_prewarm.py"
"""
import asyncio
import os
import sys
import unittest

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from musicbot import prewarm, player, state  # noqa: E402
from test_prewarm import Base, FakeFF, G, A, B  # noqa: E402


class AwaitPriming(Base):
    async def test_waits_and_keeps_claimed_song(self):
        self.ydl.delay = 0.2
        state.queues[G] = [(A, "A")]
        prewarm.prepare(G, A)
        await asyncio.sleep(0.02)
        self.assertTrue(prewarm.priming(G, A))
        state.queues[G] = []          # play_next 已經把 A 取出佇列（以前預熱完會因「不是下一首了」被丟掉）
        ok = await prewarm.await_priming(G, A)
        self.assertTrue(ok)
        self.assertIsNotNone(prewarm.take(G, A))
        self.assertEqual(len(FakeFF.made), 1)
        self.assertNotIn(G, prewarm._claimed)

    async def test_not_priming_returns_fast(self):
        self.assertFalse(await prewarm.await_priming(G, A, timeout=5))

    async def test_open_stream_uses_inflight_prime(self):
        self.ydl.delay = 0.2
        state.queues[G] = [(A, "A"), (B, "B")]
        prewarm.prepare(G, A)
        await asyncio.sleep(0.02)
        url, _t = player._take_next_song(G, None)
        opened = {"source": None}
        warm, _d, _th = await player._open_stream(G, url, opened)
        self.assertTrue(warm)
        self.assertEqual(len(FakeFF.made), 1, "不應再開第二條 FFmpeg")
        self.assertEqual(self.ydl.calls.count(A), 1)
        opened["source"].cleanup()


class AfterSeek(Base):
    async def test_near_end_prepares_next(self):
        state.queues[G] = [(B, "B")]
        self.playing(dur=200, elapsed=197)
        prewarm.after_seek(G)
        self.assertTrue(prewarm.priming(G, B) or prewarm.has(G))
        self.assertTrue(await self.wait_warm())

    async def test_far_from_end_does_nothing(self):
        state.queues[G] = [(B, "B")]
        self.playing(dur=200, elapsed=100)
        prewarm.after_seek(G)
        self.assertFalse(prewarm.priming(G, B))

    def test_lead(self):
        self.assertGreaterEqual(prewarm.LEAD, 12)


if __name__ == "__main__":
    unittest.main()
