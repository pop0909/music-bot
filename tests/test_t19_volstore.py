"""音量存檔（data/volumes.json）：存讀、壞檔、重啟續播、多伺服器、五個入口都走同一個 set_volume、延後合併寫入。
執行：python -m unittest discover -s tests -p "test_t19_volstore.py"
"""
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from musicbot import state, volstore, commands, views, extapi, webapi, idlesleep, player, prefetch, webcore  # noqa: E402
from musicbot.config import DEFAULT_VOLUME  # noqa: E402
from test_features3 import PlayerHarness, G, A  # noqa: E402

webapi.flask_app.config["LOGIN_DISABLED"] = True


def _ok(url):
    return {"url": "https://g/v?expire=%d" % (time.time() + 9999), "duration": 100, "thumbnail": "", "title": "t"}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.f = os.path.join(self.d, "volumes.json")
        self.ps = [mock.patch.object(volstore, "FILE", self.f), mock.patch.object(volstore, "SAVE_DELAY", 0.05)]
        for p in self.ps:
            p.start()
        state.volumes.clear()
        state.volume_transformers.clear()
        volstore._loaded[0] = False
        volstore._dirty[0] = False

    def tearDown(self):
        volstore.flush()
        for p in self.ps:
            p.stop()
        state.volumes.clear()
        state.volume_transformers.clear()
        volstore._loaded[0] = False

    def disk(self):
        with open(self.f, encoding="utf-8") as fh:
            return json.load(fh)


class SaveLoad(Base):
    def test_roundtrip_multi_guild(self):
        volstore.set_volume(1, 0.5)
        volstore.set_volume(2, 1.5)
        volstore.set_volume(3, 0.0)
        volstore.flush()
        self.assertEqual(self.disk(), {"v": 1, "volumes": {"1": 0.5, "2": 1.5, "3": 0.0}})
        state.volumes.clear()
        volstore._loaded[0] = False
        self.assertEqual(volstore.load(), 3)
        self.assertEqual(state.volumes, {1: 0.5, 2: 1.5, 3: 0.0})

    def test_missing_file_is_fine_and_default_applies(self):
        self.assertEqual(volstore.load(), 0)
        self.assertEqual(state.volumes.get(5, DEFAULT_VOLUME), DEFAULT_VOLUME)

    def test_clamp_and_junk_on_load(self):
        with open(self.f, "w", encoding="utf-8") as fh:
            json.dump({"v": 1, "volumes": {"1": 9, "2": -3, "3": "nan", "4": None, "x": 0.5, "5": "0.3",
                                           "6": 1e999, "-7": 0.5, "0": 0.5}}, fh)
        volstore.load()
        self.assertEqual(state.volumes, {1: 2.0, 2: 0.0, 5: 0.3})

    def test_memory_wins_over_file(self):
        with open(self.f, "w", encoding="utf-8") as fh:
            json.dump({"v": 1, "volumes": {"1": 0.9, "2": 0.8}}, fh)
        state.volumes[1] = 0.2
        volstore.load()
        self.assertEqual(state.volumes, {1: 0.2, 2: 0.8})

    def test_first_set_does_not_wipe_unloaded_file(self):
        with open(self.f, "w", encoding="utf-8") as fh:
            json.dump({"v": 1, "volumes": {"1": 0.9}}, fh)
        volstore.set_volume(2, 0.4)           # 還沒 load 就有人調音量 → 先讀再寫，不會把 guild 1 洗掉
        volstore.flush()
        self.assertEqual(self.disk()["volumes"], {"1": 0.9, "2": 0.4})

    def test_set_rejects_non_finite_and_clamps(self):
        for bad in (float("nan"), float("inf"), "abc", None):
            with self.assertRaises(ValueError):
                volstore.set_volume(1, bad)
        self.assertEqual(volstore.set_volume(1, 5), 2.0)
        self.assertEqual(volstore.set_volume(1, -1), 0.0)
        self.assertEqual(state.volumes[1], 0.0)

    def test_set_updates_live_transformer(self):
        tr = mock.Mock(); tr.volume = 1.0
        state.volume_transformers[1] = tr
        volstore.set_volume(1, 0.3)
        self.assertEqual(tr.volume, 0.3)

    def test_forget_removes_from_memory_and_file(self):
        volstore.set_volume(1, 0.5); volstore.set_volume(2, 0.6)
        volstore.flush()
        volstore.forget(1)
        volstore.flush()
        self.assertEqual(self.disk()["volumes"], {"2": 0.6})
        self.assertNotIn(1, state.volumes)

    def test_no_leftover_tmp_files(self):
        volstore.set_volume(1, 0.5); volstore.flush()
        self.assertEqual(os.listdir(self.d), ["volumes.json"])


class Corrupt(Base):
    def _check(self, content):
        with open(self.f, "w", encoding="utf-8") as fh:
            fh.write(content)
        with mock.patch.object(volstore.log, "error") as err:
            n = volstore.load()
        self.assertEqual(n, 0)
        self.assertEqual(state.volumes, {})
        self.assertFalse(os.path.exists(self.f))
        self.assertTrue(os.path.exists(self.f + ".corrupt"))
        err.assert_called_once()
        # 之後照常可以存
        volstore.set_volume(1, 0.5); volstore.flush()
        self.assertEqual(self.disk()["volumes"], {"1": 0.5})

    def test_garbage(self):
        self._check("{not json")

    def test_empty_file(self):
        self._check("")

    def test_wrong_shape(self):
        self._check("[1,2,3]")

    def test_volumes_not_dict(self):
        self._check('{"v":1,"volumes":[1]}')

    def test_write_failure_does_not_raise(self):
        volstore.set_volume(1, 0.5)
        with mock.patch.object(volstore, "write_atomic", side_effect=OSError("disk full")):
            volstore.flush()                      # 不丟例外
        self.assertTrue(volstore._dirty[0])      # 下次還會再試
        volstore.flush()
        self.assertEqual(self.disk()["volumes"], {"1": 0.5})


class Debounce(Base):
    def test_many_changes_one_write(self):
        with mock.patch.object(volstore, "write_atomic", wraps=volstore.write_atomic) as w:
            for i in range(50):
                volstore.set_volume(1, i / 100)
            self.assertEqual(w.call_count, 0)        # 延後寫
            time.sleep(0.3)
            self.assertEqual(w.call_count, 1)
        self.assertEqual(self.disk()["volumes"], {"1": 0.49})

    def test_flush_writes_immediately_and_cancels_timer(self):
        volstore.set_volume(1, 0.7)
        volstore.flush()
        self.assertEqual(self.disk()["volumes"], {"1": 0.7})
        with mock.patch.object(volstore, "write_atomic") as w:
            time.sleep(0.15)
            w.assert_not_called()


class EntryPoints(Base):
    """五個入口都經過同一個 set_volume（檔案有寫、記憶體有改）"""
    def _inter(self):
        it = mock.MagicMock()
        it.guild.id = G
        it.user.display_name = "u"
        it.response.send_message = mock.AsyncMock()
        return it

    def test_slash_command(self):
        with mock.patch.object(commands, "announce", mock.AsyncMock()):
            asyncio.run(commands.volume.callback(self._inter(), 35))
        volstore.flush()
        self.assertEqual(self.disk()["volumes"], {str(G): 0.35})

    def test_panel_buttons(self):
        v = views.MusicControlView(None)
        it = self._inter()
        it.guild_id = G
        with mock.patch.object(v, "_gid", return_value=G):
            state.volumes[G] = 0.5
            asyncio.run(v.volume_up.callback(it))
            self.assertEqual(state.volumes[G], 0.6)
            asyncio.run(v.volume_down.callback(it))
            asyncio.run(v.volume_down.callback(it))
        self.assertAlmostEqual(state.volumes[G], 0.4)
        volstore.flush()
        self.assertEqual(self.disk()["volumes"], {str(G): 0.4})

    def test_web_api(self):
        r = webapi.flask_app.test_client().post("/api/volume", json={"guild_id": G, "level": 250})
        self.assertEqual(r.get_json()["volume"], 200)
        volstore.flush()
        self.assertEqual(self.disk()["volumes"], {str(G): 2.0})

    def test_ext_api(self):
        with mock.patch.dict(os.environ, {"EXT_TOKEN": "t" * 40}), \
             mock.patch.object(extapi, "_pick_guild", return_value=G):
            r = webapi.flask_app.test_client().post(
                "/api/ext/control", json={"action": "volume", "level": 42},
                headers={"X-Ext-Token": "t" * 40, "Host": "musbot.kdns.fr"})
            self.assertEqual(r.get_json()["volume"], 42)
            bad = webapi.flask_app.test_client().post(
                "/api/ext/control", json={"action": "volume", "level": "x"},
                headers={"X-Ext-Token": "t" * 40, "Host": "musbot.kdns.fr"})
            self.assertEqual(bad.status_code, 400)
        volstore.flush()
        self.assertEqual(self.disk()["volumes"], {str(G): 0.42})

    def test_web_set_volume(self):
        asyncio.run(webcore.web_set_volume(G, 55))
        volstore.flush()
        self.assertEqual(self.disk()["volumes"], {str(G): 0.55})

    def test_no_direct_writes_left(self):
        """所有寫 volumes[...] 的地方都集中在 volstore（之後新增入口忘了存檔會在這裡被抓到）"""
        import re
        root = os.path.dirname(extapi.__file__)
        bad = []
        for fn in os.listdir(root):
            if fn.endswith(".py") and fn != "volstore.py":
                with open(os.path.join(root, fn), encoding="utf-8") as fh:
                    t = fh.read()
                if re.search(r"\bvolumes\[[^\]]+\]\s*=[^=]", t) or re.search(r"\bvolumes\.(pop|update|setdefault|clear)\(", t):
                    bad.append(fn)
        self.assertEqual(bad, [])


class RestartResume(PlayerHarness):
    """重啟後：讀回存檔 → 自動續播的第一首用存的音量（不是 1%）；其他伺服器不受影響"""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.d = tempfile.mkdtemp()
        self.f = os.path.join(self.d, "volumes.json")
        p = mock.patch.object(volstore, "FILE", self.f)
        p.start(); self.addCleanup(p.stop)
        volstore._loaded[0] = False

    async def test_resume_after_restart_uses_saved_volume(self):
        with open(self.f, "w", encoding="utf-8") as fh:
            json.dump({"v": 1, "volumes": {str(G): 0.65, str(G + 1): 0.2}}, fh)
        state.volumes.clear()                     # 模擬剛重啟：記憶體是空的
        idlesleep.saved.clear(); idlesleep.asleep.clear()
        member = mock.Mock(bot=False)
        chan = mock.Mock(id=11, members=[member]); chan.name = "c"
        guild = mock.Mock(); guild.get_channel = lambda cid: chan
        session = {"ts": time.time(), "guilds": {str(G): {"loop_mode": "all", "channel": {"id": 11, "name": "c"},
                                                          "queue": [(A, "Song A")], "position": 0, "playing": True}}}
        sess = os.path.join(self.d, "voice_session.json")
        with open(sess, "w", encoding="utf-8") as fh:
            json.dump(session, fh)

        async def fake_connect(g, ch):
            state.voice_clients[G] = self.vc

        async def reconnect(gid):
            state.voice_clients[gid] = self.vc
            return self.vc
        with mock.patch.object(idlesleep, "SESSION_FILE", sess), \
             mock.patch.object(idlesleep, "SAVED_FILE", os.path.join(self.d, "s.json")), \
             mock.patch("musicbot.bot.client", mock.Mock(get_guild=lambda gid: guild)), \
             mock.patch.object(player, "connect_voice", fake_connect), \
             mock.patch.object(webcore, "ensure_voice_connected", reconnect), \
             mock.patch.object(prefetch, "extract_stream", _ok):
            await idlesleep.resume_after_restart()
        self.assertEqual(state.volumes[G], 0.65)
        self.assertEqual(state.volumes[G + 1], 0.2)
        self.assertEqual(state.loop_modes.get(G), "all")
        self.assertEqual(player.discord.PCMVolumeTransformer.call_args.kwargs["volume"], 0.65)

    async def test_new_guild_without_saved_volume_uses_default(self):
        state.volumes.clear()
        volstore.load()
        state.queues[G] = [(A, "Song A")]
        with mock.patch.object(prefetch, "extract_stream", _ok):
            await player.play_next(G)
        self.assertEqual(player.discord.PCMVolumeTransformer.call_args.kwargs["volume"], DEFAULT_VOLUME)


class GuildRemoveTouchesFile(Base):
    def test_remove_guild_updates_file(self):
        from musicbot import bot
        from musicbot import player_voice
        volstore.set_volume(G, 0.5); volstore.set_volume(G + 1, 0.6); volstore.flush()
        g = mock.Mock(); g.id = G; g.name = "x"
        with mock.patch.object(player_voice, "leave_voice", mock.AsyncMock(return_value=True)):
            asyncio.run(bot.on_guild_remove(g))
        volstore.flush()
        self.assertEqual(self.disk()["volumes"], {str(G + 1): 0.6})


if __name__ == "__main__":
    unittest.main()
