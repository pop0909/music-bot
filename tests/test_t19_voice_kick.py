"""t19 第三批：bot 被踢 / 被移出語音時清狀態並記下佇列；舊的 5 分鐘空頻道離開已移除（交給 idlesleep）。
執行：python -m unittest discover -s tests -p "test_t19_voice_kick.py"
"""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from musicbot import bot, idlesleep, player, player_voice, state  # noqa: E402

G = 6464


def ch(cid, name="c"):
    return types.SimpleNamespace(id=cid, name=name)


def vs(c):
    return types.SimpleNamespace(channel=c)


class Guild:
    def __init__(self):
        self.id = G
        self.voice_client = None


class Kick(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        player_voice._deliberate.clear()
        for d in (state.queues, state.now_playing, state.now_playing_url, state.voice_clients,
                  state.current_voice_channel, idlesleep.saved):
            d.pop(G, None)
        self.d = tempfile.mkdtemp()
        self.p = [mock.patch.object(idlesleep, "SAVED_FILE", os.path.join(self.d, "s.json")),
                  mock.patch.object(idlesleep, "SESSION_FILE", os.path.join(self.d, "v.json")),
                  mock.patch.object(player_voice, "KICK_RECHECK", 0),
                  mock.patch.object(player, "_update_panel", mock.AsyncMock())]
        for x in self.p: x.start()
        self.panel = player._update_panel

    def tearDown(self):
        for x in self.p: x.stop()
        for d in (state.queues, state.now_playing, state.now_playing_url, state.voice_clients, idlesleep.saved):
            d.pop(G, None)

    async def test_kicked_clears_state_and_keeps_queue(self):
        g = Guild()
        state.queues[G] = [("u2", "B")]
        state.now_playing[G] = "A"; state.now_playing_url[G] = "u1"
        state.voice_clients[G] = mock.Mock()
        state.current_voice_channel[G] = {"id": 1, "name": "c"}
        with mock.patch.object(player, "_elapsed", return_value=33):
            await player_voice.on_self_voice_update(g, vs(ch(1)), vs(None))
        self.assertNotIn(G, state.now_playing)
        self.assertNotIn(G, state.voice_clients)
        self.assertEqual(state.queues[G], [])
        self.assertEqual(idlesleep.saved[G]["queue"], [("u1", "A"), ("u2", "B")])
        self.assertEqual(idlesleep.saved[G]["position"], 33)
        self.assertTrue(os.path.exists(idlesleep.SAVED_FILE))
        self.assertIn("移出語音", self.panel.await_args.args[1])

    async def test_deliberate_leave_ignored(self):
        g = Guild()
        state.now_playing[G] = "A"; state.now_playing_url[G] = "u1"
        player_voice.mark_deliberate(G)
        await player_voice.on_self_voice_update(g, vs(ch(1)), vs(None))
        self.assertEqual(state.now_playing.get(G), "A")
        self.panel.assert_not_awaited()

    async def test_reconnected_meanwhile_ignored(self):
        g = Guild()
        g.voice_client = mock.Mock(is_connected=lambda: True)
        state.now_playing[G] = "A"
        await player_voice.on_self_voice_update(g, vs(ch(1)), vs(None))
        self.assertEqual(state.now_playing.get(G), "A")

    async def test_moved_updates_channel(self):
        g = Guild()
        state.current_voice_channel[G] = {"id": 1, "name": "old"}
        state.now_playing[G] = "A"
        await player_voice.on_self_voice_update(g, vs(ch(1, "old")), vs(ch(2, "new")))
        self.assertEqual(state.current_voice_channel[G], {"id": 2, "name": "new"})
        self.assertEqual(state.now_playing.get(G), "A")      # 被移動不影響播放

    async def test_leave_voice_marks_deliberate(self):
        g = Guild()
        with mock.patch.object(player.audio, "fade_out_stop", mock.AsyncMock()):
            await player_voice.leave_voice(G, g)
        self.assertTrue(player_voice._was_deliberate(G))


class BotEvent(unittest.IsolatedAsyncioTestCase):
    async def test_only_self_handled_and_no_legacy_timer(self):
        me = types.SimpleNamespace(id=1)
        human = types.SimpleNamespace(id=2, bot=False, guild=Guild())
        with mock.patch.object(type(bot.client), "user", new_callable=mock.PropertyMock, return_value=me), \
             mock.patch.object(player_voice, "on_self_voice_update", mock.AsyncMock()) as h:
            await bot.on_voice_state_update(human, vs(ch(1)), vs(None))
            h.assert_not_awaited()
            self.assertNotIn(G, state.idle_leave_tasks)          # 舊的 5 分鐘離開排程不見了
            selfm = types.SimpleNamespace(id=1, bot=True, guild=Guild())
            await bot.on_voice_state_update(selfm, vs(ch(1)), vs(None))
            h.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
