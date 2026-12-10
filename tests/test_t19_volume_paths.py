"""perf 第一階段（項目 2）補強：音量在各種「清狀態」路徑之後仍保留；被踢出 guild 才清。
執行：python -m unittest discover -s tests -p "test_t19_volume_paths.py"
"""
import asyncio
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from musicbot import state, player, prefetch, idlesleep, player_voice, webcore, commands  # noqa: E402
from test_features3 import PlayerHarness, G, A  # noqa: E402


def _ok(url):
    return {"url": "https://g/v?expire=%d" % (time.time() + 9999), "duration": 100, "thumbnail": "", "title": "t"}


def _played_volume():
    return player.discord.PCMVolumeTransformer.call_args.kwargs["volume"]


class SleepResume(PlayerHarness):
    """休眠 → 恢復佇列開播：用的是使用者設的音量，不是預設 1%"""
    async def test_sleep_then_restore_keeps_volume(self):
        d = tempfile.mkdtemp()
        state.volumes[G] = 0.4
        state.queues[G] = [(A, "Song A")]
        guild = types.SimpleNamespace(id=G, name="g", voice_client=self.vc)

        async def fake_leave(gid, g):                      # leave_voice 會清播放狀態（用 _clear_guild_state 代表）
            await player._clear_guild_state(gid)
        with mock.patch.object(idlesleep, "SAVED_FILE", os.path.join(d, "s.json")), \
             mock.patch.object(idlesleep, "SESSION_FILE", os.path.join(d, "v.json")), \
             mock.patch.object(player.audio, "fade_out_stop", mock.AsyncMock()), \
             mock.patch.object(player, "_update_panel", mock.AsyncMock()), \
             mock.patch.object(player, "leave_voice", mock.AsyncMock(side_effect=fake_leave)) as lv:
            await idlesleep.go_to_sleep(G, guild)
            lv.assert_awaited()
            self.assertTrue(idlesleep.is_asleep(G))
            self.assertEqual(state.volumes[G], 0.4)
            async def reconnect(gid):
                state.voice_clients[gid] = self.vc
                return self.vc
            with mock.patch.object(webcore, "ensure_voice_connected", reconnect), \
                 mock.patch.object(prefetch, "extract_stream", _ok):
                r = await idlesleep.restore(G, play=True)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(_played_volume(), 0.4)


class KickedFromVoice(PlayerHarness):
    async def test_kick_keeps_volume_then_replay(self):
        d = tempfile.mkdtemp()
        state.volumes[G] = 0.7
        state.now_playing[G] = "A"
        state.now_playing_url[G] = A
        g = types.SimpleNamespace(id=G, voice_client=None)
        before = types.SimpleNamespace(channel=types.SimpleNamespace(id=1, name="c"))
        after = types.SimpleNamespace(channel=None)
        player_voice._deliberate.pop(G, None)
        with mock.patch.object(idlesleep, "SAVED_FILE", os.path.join(d, "s.json")), \
             mock.patch.object(idlesleep, "SESSION_FILE", os.path.join(d, "v.json")), \
             mock.patch.object(player_voice, "KICK_RECHECK", 0), \
             mock.patch.object(player, "_update_panel", mock.AsyncMock()):
            await player_voice.on_self_voice_update(g, before, after)
        self.assertNotIn(G, state.now_playing)            # 播放狀態確實清掉了
        self.assertEqual(state.volumes[G], 0.7)           # 音量保留
        state.voice_clients[G] = self.vc
        state.queues[G] = [(A, "Song A")]
        with mock.patch.object(prefetch, "extract_stream", _ok):
            await player.play_next(G)
        self.assertEqual(_played_volume(), 0.7)


class GuildRemoved(unittest.TestCase):
    def test_remove_guild_clears_volume_but_not_others(self):
        from musicbot import bot
        state.volumes[G] = 0.5
        state.volumes[G + 1] = 0.6
        g = mock.Mock(); g.id = G; g.name = "x"
        with mock.patch.object(player_voice, "leave_voice", mock.AsyncMock(return_value=True)):
            asyncio.run(bot.on_guild_remove(g))
        self.assertNotIn(G, state.volumes)
        self.assertEqual(state.volumes[G + 1], 0.6)
        state.volumes.pop(G + 1, None)


class VolumeCommandWithoutSource(PlayerHarness):
    """沒在播（沒有 transformer）時 /volume：只記下，不丟例外；下一首用這個音量。0% 也要記得"""
    def _inter(self):
        it = mock.MagicMock()
        it.guild.id = G
        it.user.display_name = "u"
        it.response.send_message = mock.AsyncMock()
        return it

    async def _set(self, level):
        it = self._inter()
        with mock.patch.object(commands, "announce", mock.AsyncMock()):
            await commands.volume.callback(it, level)
        it.response.send_message.assert_awaited_once()

    async def test_set_before_any_playback(self):
        self.assertNotIn(G, state.volume_transformers)
        await self._set(30)
        self.assertEqual(state.volumes[G], 0.3)
        state.queues[G] = [(A, "Song A")]
        with mock.patch.object(prefetch, "extract_stream", _ok):
            await player.play_next(G)
        self.assertEqual(_played_volume(), 0.3)

    async def test_zero_percent_is_remembered(self):
        await self._set(0)
        self.assertEqual(state.volumes[G], 0.0)
        state.queues[G] = [(A, "Song A")]
        with mock.patch.object(prefetch, "extract_stream", _ok):
            await player.play_next(G)
        self.assertEqual(_played_volume(), 0.0)

    async def test_set_after_stop_survives_stop_cycle(self):
        await player._clear_guild_state(G)
        await self._set(80)
        await player._clear_guild_state(G)
        self.assertEqual(state.volumes[G], 0.8)


if __name__ == "__main__":
    unittest.main()
