"""perf 第一階段（項目 3a / 3c）補強：等進行中預熱的逾時 / 失敗 / 取消路徑、跳轉後預熱的去重。
執行：python -m unittest discover -s tests -p "test_t19_prewarm_paths.py"
"""
import asyncio
import functools
import os
import sys
import time
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from musicbot import prewarm, player, state  # noqa: E402
from test_prewarm import Base, FakeFF, G, A, B  # noqa: E402


class AwaitPrimingPaths(Base):
    async def test_timeout_returns_false_and_cleans_claim(self):
        gate = self.ydl.block(A)
        state.queues[G] = [(A, "A")]
        prewarm.prepare(G, A)
        await asyncio.sleep(0.02)
        t0 = time.monotonic()
        ok = await prewarm.await_priming(G, A, timeout=0.15)
        self.assertFalse(ok)
        self.assertLess(time.monotonic() - t0, 0.6)
        self.assertNotIn(G, prewarm._claimed)
        gate.set()

    async def test_open_stream_falls_back_after_timeout_and_late_prime_is_dropped(self):
        gate = self.ydl.block(A)
        state.queues[G] = [(A, "A"), (B, "B")]
        prewarm.prepare(G, A)
        await asyncio.sleep(0.02)
        url, _t = player._take_next_song(G, None)      # play_next 已把 A 取出佇列
        short = functools.partial(prewarm.await_priming, timeout=0.1)
        opened = {"source": None}
        threading_release = asyncio.get_running_loop().call_later(0.25, gate.set)
        with mock.patch.object(prewarm, "await_priming", short):
            warm, _d, _th = await player._open_stream(G, url, opened)
        self.assertFalse(warm)                          # 逾時 → 自己開
        self.assertIsNotNone(opened["source"])
        await asyncio.sleep(0.4)                        # 晚到的預熱做完：不是「下一首」了 → 收掉，不留著佔 FFmpeg
        self.assertFalse(prewarm.has(G))
        late = [f for f in FakeFF.made if f is not getattr(opened["source"], "original", opened["source"])]
        self.assertTrue(all(f.cleaned for f in late), "晚到的預熱來源要被清掉")
        self.assertNotIn(G, prewarm._claimed)
        opened["source"].cleanup()
        threading_release.cancel()

    async def test_priming_failure_returns_false_then_open_normally(self):
        self.ydl.fail_times = 1
        self.ydl.delay = 0.1
        state.queues[G] = [(A, "A")]
        prewarm.prepare(G, A)
        await asyncio.sleep(0.02)
        url, _t = player._take_next_song(G, None)
        opened = {"source": None}
        t0 = time.monotonic()
        warm, _d, _th = await player._open_stream(G, url, opened)
        self.assertFalse(warm)
        self.assertIsNotNone(opened["source"])          # 預熱失敗不影響開播
        self.assertLess(time.monotonic() - t0, 3)
        self.assertNotIn(G, prewarm._priming)
        opened["source"].cleanup()

    async def test_discard_while_waiting_does_not_hang(self):
        gate = self.ydl.block(A)
        state.queues[G] = [(A, "A")]
        prewarm.prepare(G, A)
        await asyncio.sleep(0.02)
        waiter = asyncio.create_task(prewarm.await_priming(G, A, timeout=5))
        await asyncio.sleep(0.05)
        prewarm.discard(G)                               # 使用者按停止 / 離開
        ok = await asyncio.wait_for(waiter, 1.0)
        self.assertFalse(ok)
        self.assertNotIn(G, prewarm._claimed)
        gate.set()

    async def test_waiter_cancelled_cleans_claim(self):
        gate = self.ydl.block(A)
        state.queues[G] = [(A, "A")]
        prewarm.prepare(G, A)
        await asyncio.sleep(0.02)
        waiter = asyncio.create_task(prewarm.await_priming(G, A, timeout=5))
        await asyncio.sleep(0.05)
        self.assertEqual(prewarm._claimed.get(G), A)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertNotIn(G, prewarm._claimed)
        gate.set()

    async def test_other_song_priming_is_not_awaited(self):
        gate = self.ydl.block(B)
        state.queues[G] = [(B, "B")]
        prewarm.prepare(G, B)
        await asyncio.sleep(0.02)
        t0 = time.monotonic()
        self.assertFalse(await prewarm.await_priming(G, A, timeout=5))     # 在熱的是 B，不是 A
        self.assertLess(time.monotonic() - t0, 0.2)
        gate.set()


class AfterSeekDedupe(Base):
    async def test_seek_twice_one_prepare(self):
        state.queues[G] = [(B, "B")]
        self.ydl.delay = 0.15
        self.playing(dur=200, elapsed=196)
        prewarm.after_seek(G)
        prewarm.after_seek(G)                            # 連續跳轉
        await asyncio.sleep(0.02)
        prewarm.after_seek(G)
        self.assertTrue(await self.wait_warm())
        self.assertEqual(len(FakeFF.made), 1)
        self.assertEqual(self.ydl.calls.count(B), 1)

    async def test_seek_after_already_warm_is_noop(self):
        state.queues[G] = [(B, "B")]
        self.playing(dur=200, elapsed=196)
        prewarm.after_seek(G)
        self.assertTrue(await self.wait_warm())
        prewarm.after_seek(G)
        await asyncio.sleep(0.05)
        self.assertEqual(len(FakeFF.made), 1)

    async def test_watcher_and_seek_share_one_prime(self):
        state.queues[G] = [(B, "B")]
        self.ydl.delay = 0.15
        self.playing(dur=200, elapsed=196)
        prewarm.start(G, 1)                              # 監看也想熱同一首
        prewarm.after_seek(G)
        self.assertTrue(await self.wait_warm())
        await asyncio.sleep(0.1)
        self.assertEqual(len(FakeFF.made), 1)
        self.assertEqual(self.ydl.calls.count(B), 1)

    async def test_seek_noop_cases(self):
        state.queues[G] = [(B, "B")]
        self.playing(dur=200, elapsed=196)
        state.song_start_times.pop(G)                    # 暫停中
        prewarm.after_seek(G)
        state.song_durations[G] = 0                      # 直播
        state.song_start_times[G] = time.time()
        prewarm.after_seek(G)
        self.playing(dur=200, elapsed=196)
        state.loop_modes[G] = "one"
        state.queues[G] = []                             # 單曲循環且佇列空 → 沒有下一首
        prewarm.after_seek(G)
        await asyncio.sleep(0.05)
        self.assertEqual(FakeFF.made, [])

    async def test_boundary_at_lead(self):
        state.queues[G] = [(B, "B")]
        self.playing(dur=200, elapsed=200 - prewarm.LEAD - 1)     # 剩 LEAD+1 秒：還不用
        prewarm.after_seek(G)
        await asyncio.sleep(0.05)
        self.assertEqual(FakeFF.made, [])
        self.playing(dur=200, elapsed=200 - prewarm.LEAD + 1)     # 剩 LEAD-1 秒：馬上熱
        prewarm.after_seek(G)
        self.assertTrue(await self.wait_warm())


if __name__ == "__main__":
    unittest.main()
