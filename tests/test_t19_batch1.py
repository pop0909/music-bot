"""t19 第一批：停止後音量保留、停止後不自動推薦、「播這首」連不上語音不重複、開播競態不吃歌。
執行：python -m unittest discover -s tests -p "test_t19_batch1.py"
"""
import os
import sys
import time
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from musicbot import state, player, prefetch, autoplay, webcore  # noqa: E402
from test_features3 import PlayerHarness, reset_state, G, A, B  # noqa: E402

C = "https://www.youtube.com/watch?v=CCCCCCCCCCC"


def _ok(url):
    return {"url": "https://g/v?expire=%d" % (time.time() + 9999), "duration": 100, "thumbnail": "", "title": "t"}


class VolumeKept(PlayerHarness):
    async def test_clear_keeps_volume(self):
        state.volumes[G] = 0.5
        state.now_playing[G] = "x"
        state.volume_transformers[G] = object()
        await player._clear_guild_state(G)
        self.assertEqual(state.volumes[G], 0.5)
        self.assertNotIn(G, state.now_playing)
        self.assertNotIn(G, state.volume_transformers)

    async def test_stop_then_play_uses_saved_volume(self):
        state.volumes[G] = 0.5
        with mock.patch.object(player.audio, "fade_out_stop", mock.AsyncMock()), \
             mock.patch.object(player, "_update_panel", mock.AsyncMock()):
            await player.stop_playback(G, vc=self.vc)
        state.queues[G] = [(A, "Song A")]
        with mock.patch.object(prefetch, "extract_stream", _ok):
            await player.play_next(G)
        vol = player.discord.PCMVolumeTransformer.call_args.kwargs["volume"]
        self.assertEqual(vol, 0.5)


class StopNoAutoplay(PlayerHarness):
    async def test_stop_does_not_pull_recommendation(self):
        autoplay.set_enabled(G, True)
        state.queues[G] = [(A, "Song A")]
        with mock.patch.object(player.audio, "fade_out_stop", mock.AsyncMock()), \
             mock.patch.object(player, "_update_panel", mock.AsyncMock()):
            await player.stop_playback(G, vc=self.vc)
            await player.play_next(G)            # vc.stop() 觸發的 after_play
        autoplay.find_next.assert_not_awaited()
        self.assertFalse(state.queues.get(G))
        self.assertNotIn(G, state.user_stopped)  # 用過就清掉

    async def test_autoplay_resumes_after_new_song(self):
        autoplay.set_enabled(G, True)
        with mock.patch.object(player.audio, "fade_out_stop", mock.AsyncMock()), \
             mock.patch.object(player, "_update_panel", mock.AsyncMock()):
            await player.stop_playback(G, vc=self.vc)   # 沒在播：vc.stop() 不會觸發 after_play
        state.queues[G] = [(A, "Song A")]
        with mock.patch.object(prefetch, "extract_stream", _ok):
            await player.play_next(G)                   # 又點了一首 → 開播成功
        self.assertNotIn(G, state.user_stopped)
        self.vc.playing = False
        with mock.patch.object(player, "_update_panel", mock.AsyncMock()):
            await player.play_next(G)                   # 播完 → 照常找推薦
        autoplay.find_next.assert_awaited()

    async def test_random_loop_also_skipped(self):
        state.local_playlist[:] = [{"url": B, "title": "B"}]
        state.user_stopped[G] = True
        state.random_loop_guilds[G] = True
        with mock.patch.object(player, "_update_panel", mock.AsyncMock()):
            await player.play_next(G)
        self.assertFalse(state.queues.get(G))


class PlayIndexNoDuplicate(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        reset_state()

    async def test_voice_fail_restores_queue(self):
        state.queues[G] = [(A, "A"), (B, "B"), (C, "C")]
        with mock.patch.object(webcore, "ensure_voice_connected", mock.AsyncMock(return_value=None)), \
             mock.patch.object(webcore, "_arm_upcoming", lambda *a, **k: None):
            r = await webcore.web_play_index(G, 2)
        self.assertEqual(r["status"], "error")
        self.assertEqual([t for _, t in state.queues[G]], ["A", "B", "C"])


class StartRaceKeepsSong(PlayerHarness):
    async def test_other_path_started_puts_song_back(self):
        state.queues[G] = [(A, "Song A"), (B, "Song B")]
        src = mock.MagicMock()

        async def fake_open(gid, url, opened):
            opened["source"] = src
            self.vc.playing = True          # 期間別的路徑（恢復播放 / 跳轉）開播了
            return None, 100, ""
        with mock.patch.object(player, "_open_stream", fake_open):
            await player._play_next_locked(G)
        src.cleanup.assert_called_once()
        self.assertEqual([u for u, _ in state.queues[G]], [A, B])

    async def test_stopped_during_open_does_not_put_back(self):
        state.queues[G] = [(A, "Song A")]
        src = mock.MagicMock()

        async def fake_open(gid, url, opened):
            opened["source"] = src
            state.voice_clients.pop(G, None)   # 期間被按停止 / 離開
            state.queues[G] = []
            return None, 100, ""
        with mock.patch.object(player, "_open_stream", fake_open):
            await player._play_next_locked(G)
        self.assertEqual(state.queues[G], [])

    async def test_loop_all_put_back_no_duplicate(self):
        state.loop_modes[G] = "all"
        state.queues[G] = [(A, "Song A"), (B, "Song B")]

        async def fake_open(gid, url, opened):
            opened["source"] = mock.MagicMock()
            self.vc.playing = True
            return None, 100, ""
        with mock.patch.object(player, "_open_stream", fake_open):
            await player._play_next_locked(G)
        self.assertEqual([u for u, _ in state.queues[G]], [A, B])


if __name__ == "__main__":
    unittest.main()
