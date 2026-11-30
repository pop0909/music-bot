"""t19 第三批：控制面板進度更新失敗不再整個停掉（NotFound 拿掉面板、HTTP 錯誤退避、其他錯誤下一輪再試）。
執行：python -m unittest discover -s tests -p "test_t19_panel_retry.py"
"""
import asyncio
import os
import sys
import time
import unittest
from unittest import mock

import discord

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from musicbot import player, state  # noqa: E402
from test_panel_ratelimit import Msg, Chan  # noqa: E402

G = 4343
_REAL_SLEEP = asyncio.sleep


def http_exc(status=500, cls=discord.HTTPException):
    r = mock.Mock(status=status, reason="x")
    return cls(r, "boom")


class FlakyMsg(Msg):
    def __init__(self, errors):
        super().__init__(age=60)
        self.errors = list(errors)
        self.tries = 0

    async def edit(self, content=None, view=None):
        self.tries += 1
        if self.errors:
            e = self.errors.pop(0)
            if e is not None:
                raise e
        self.edits.append(content)
        await _REAL_SLEEP(0)


class PanelRetry(unittest.IsolatedAsyncioTestCase):
    async def _run(self, ticks, panel):
        ch = Chan(); panel.channel = ch
        state.control_panels[G] = panel
        state.now_playing[G] = "歌"
        state.song_durations[G] = 300
        state.song_start_times[G] = time.time() - 10
        state.progress_versions[G] = 1
        n = {"i": 0, "ensure": 0}

        async def fake_sleep(_):
            n["i"] += 1
            state.song_start_times[G] -= 5           # 每輪進度都不同 → 每輪都要 PATCH
            if n["i"] > ticks:
                state.progress_versions[G] = 2
            await _REAL_SLEEP(0)

        def ens(g): n["ensure"] += 1
        with mock.patch.object(player.asyncio, "sleep", fake_sleep), \
             mock.patch.object(player.prefetch, "ensure", ens), \
             mock.patch("musicbot.views.MusicControlView", lambda g: object()):
            await player.progress_updater(G, ch, 1)
        for d in (state.control_panels, state.now_playing, state.song_start_times, state.progress_versions):
            d.pop(G, None)
        return n

    async def test_http_error_then_success_keeps_updating(self):
        m = FlakyMsg([http_exc()])
        n = await self._run(6, m)
        self.assertGreaterEqual(len(m.edits), 3)     # 失敗一次後還有繼續更新
        self.assertEqual(n["ensure"], 6)             # 預先解析的重新瞄準沒被一起停掉

    async def test_backoff_and_give_up(self):
        m = FlakyMsg([http_exc(429)] * 50)
        n = await self._run(40, m)
        self.assertEqual(m.tries, player.PANEL_EDIT_MAX_FAILS)   # 退避後最多試 5 次
        self.assertEqual(n["ensure"], 40)

    async def test_not_found_drops_panel(self):
        m = FlakyMsg([http_exc(404, discord.NotFound)])
        await self._run(4, m)
        self.assertEqual(m.tries, 1)
        self.assertNotIn(G, state.control_panels)

    async def test_other_error_retries_next_tick(self):
        m = FlakyMsg([RuntimeError("x"), None, None])
        await self._run(3, m)
        self.assertEqual(m.tries, 3)
        self.assertEqual(len(m.edits), 2)


if __name__ == "__main__":
    unittest.main()
