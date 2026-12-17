"""語音連線 / 自動重連的競態修正（2026-12-17 19:15–19:18 連上約 2 秒就被踢）。
執行：python -m unittest discover -s tests -p "test_voice_race.py"

假的 VoiceClient / Guild / Channel 模擬 discord.py 2.7.1 的關鍵行為：
- channel.connect() 先把新 VoiceClient 登記到 guild（guild.voice_client），失敗時不回傳它建立的物件；
  已經有登記 → ClientException「Already connected」。
- VoiceClient.disconnect(force=True) 對「整個伺服器」送離開語音；cleanup() 無條件移除 guild 目前登記的連線。
- 失敗 / 逾時的嘗試收尾時自己送離開語音（_wrap_connect → disconnect）。
- reconnect=True 的連線斷線後，背景 _runner 會自己重連。
"""
import asyncio
import os
import sys
import types
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import discord  # noqa: E402
from musicbot import idlesleep, player, player_voice, state, webcore  # noqa: E402

G = 7373


class Guild:
    def __init__(self, gid=G):
        self.id = gid
        self.name = "g"
        self.voice_client = None
        self.channels = {}
        self.bot_channel = None          # Discord 那邊認為 bot 在哪個頻道
        self.leave_signals = 0           # 收到幾次「離開語音」（change_voice_state(channel=None)）
        self.events = []

    def get_channel(self, cid):
        return self.channels.get(cid)

    def leave(self, why):
        self.leave_signals += 1
        self.bot_channel = None
        self.events.append(("leave", why))


class Conn:
    """VoiceClient._connection（discord.py VoiceConnectionState）"""
    def __init__(self):
        self.reconnect = True
        self._connector = None
        self._runner = None
        self.ws = None
        self.socket = None


class VC:
    def __init__(self, guild, channel, connected=True):
        self.guild = guild
        self.channel = channel
        self.connected = connected
        self._connection = Conn()
        self.disconnects = 0
        self.cleanups = 0

    def is_connected(self):
        return self.connected

    def is_playing(self):
        return False

    def is_paused(self):
        return False

    def stop(self):
        pass

    async def disconnect(self, force=False):
        self.disconnects += 1
        self.connected = False
        self.guild.leave("disconnect")       # 對整個伺服器生效
        self.cleanup()

    def cleanup(self):
        self.cleanups += 1
        self.guild.voice_client = None       # 無條件移除目前登記的

    async def move_to(self, ch):
        if ch is None:
            self.guild.leave("move_to none")
            self.connected = False
            self.guild.voice_client = None
            return
        self.channel = ch
        self.guild.bot_channel = ch


class Channel(discord.VoiceChannel):
    """不呼叫 discord.VoiceChannel.__init__，只需要 isinstance 判斷與 connect"""
    def __init__(self, cid, guild):
        self.id = cid
        self.name = f"ch{cid}"
        self.guild = guild
        self.calls = 0
        self.plan = []           # 每次 connect 的行為：("ok",) / ("hang", event, outcome) / ("fail",) / ("already",)
        self.created = []
        guild.channels[cid] = self

    async def connect(self, *, timeout=60.0, reconnect=True, **kw):
        self.calls += 1
        if self.guild.voice_client is not None:
            raise discord.ClientException("Already connected to a voice channel.")
        vc = VC(self.guild, self, connected=False)
        vc._connection.reconnect = reconnect
        self.created.append(vc)
        self.guild.voice_client = vc                 # abc.Connectable.connect：先登記
        step = self.plan.pop(0) if self.plan else ("ok",)
        if step[0] == "hang":
            try:
                await step[1].wait()
            except asyncio.CancelledError:
                raise
            step = step[2]
        if step[0] == "ok":
            vc.connected = True
            self.guild.bot_channel = self
            if reconnect:
                vc._connection._runner = asyncio.get_running_loop().create_task(asyncio.Event().wait())
            return vc
        # 失敗：discord.py 收尾 disconnect → 對整個伺服器送離開語音 + cleanup
        vc.connected = False
        self.guild.leave("attempt failed")
        vc.cleanup()
        if step[0] == "fail":
            raise RuntimeError("connect failed")
        raise asyncio.TimeoutError()


def vs(c):
    return types.SimpleNamespace(channel=c)


class RaceBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        player_voice._deliberate.clear()
        player_voice._voice_locks.clear()
        for d in (state.voice_clients, state.current_voice_channel, state.queues, state.idle_leave_tasks,
                  state.now_playing, state.now_playing_url, idlesleep.saved, idlesleep.asleep):
            d.pop(G, None)
        self.p = [mock.patch.object(player_voice.asyncio, "sleep", self._fast_sleep()),
                  mock.patch.object(player, "_update_panel", mock.AsyncMock()),
                  mock.patch.object(player.audio, "fade_out_stop", mock.AsyncMock()),
                  mock.patch.object(player_voice, "KICK_RECHECK", 0)]
        for x in self.p:
            x.start()
        self.g = Guild()
        self.a = Channel(1, self.g)
        self.b = Channel(2, self.g)

    def tearDown(self):
        for x in self.p:
            x.stop()
        for d in (state.voice_clients, state.current_voice_channel, state.queues, idlesleep.saved, idlesleep.asleep):
            d.pop(G, None)

    @staticmethod
    def _fast_sleep():
        real = asyncio.sleep

        async def fast(delay, *a, **k):
            return await real(0)
        return fast

    async def settle(self, n=5):
        for _ in range(n):
            await asyncio.sleep(0)


class Concurrent(RaceBase):
    async def test_concurrent_entries_connect_once(self):
        """ext/add、restore、play、/api/join 同時進來：只建立一次連線，其他等到鎖後直接用已連上的"""
        gate = asyncio.Event()
        self.a.plan = [("hang", gate, ("ok",))]
        state.current_voice_channel[G] = {"id": 1, "name": "ch1"}
        with mock.patch.object(webcore.client, "get_guild", return_value=self.g):
            tasks = [
                asyncio.create_task(webcore.ensure_voice_connected(G)),          # ext/add
                asyncio.create_task(webcore.ensure_voice_connected(G)),          # restore
                asyncio.create_task(player.connect_voice(self.g, self.a)),       # play / 指令
                asyncio.create_task(webcore.web_join_voice(G, 1)),               # /api/join
                asyncio.create_task(webcore.ensure_voice_connected(G)),          # queue/play
            ]
            await self.settle(10)
            self.assertEqual(self.a.calls, 1, "同時只能有一組握手")
            gate.set()
            res = await asyncio.gather(*tasks)
        self.assertEqual(self.a.calls, 1)
        vc = self.g.voice_client
        self.assertIsNotNone(vc)
        self.assertTrue(vc.is_connected())
        for r in res[:3] + res[4:]:
            self.assertIs(r, vc)
        self.assertEqual(res[3]["status"], "joined")
        self.assertEqual(self.g.leave_signals, 0)
        self.assertIs(state.voice_clients[G], vc)

    async def test_concurrent_join_other_channel_moves_instead_of_reconnecting(self):
        gate = asyncio.Event()
        self.a.plan = [("hang", gate, ("ok",))]
        t1 = asyncio.create_task(player.connect_voice(self.g, self.a))
        await self.settle()
        t2 = asyncio.create_task(player.connect_voice(self.g, self.b))
        await self.settle()
        gate.set()
        vc1, vc2 = await asyncio.gather(t1, t2)
        self.assertIs(vc1, vc2)
        self.assertEqual(self.a.calls + self.b.calls, 1)
        self.assertIs(vc2.channel, self.b)
        self.assertEqual(state.current_voice_channel[G]["id"], 2)

    async def test_web_timeout_retry_does_not_start_second_handshake(self):
        """run_async 15 秒逾時回「處理中」但背景協程繼續跑；使用者重按只會排隊，不會再開一組"""
        gate = asyncio.Event()
        self.a.plan = [("hang", gate, ("ok",))]
        state.current_voice_channel[G] = {"id": 1, "name": "ch1"}
        loop = asyncio.get_running_loop()
        fake_client = mock.Mock(loop=loop, get_guild=mock.Mock(return_value=self.g))
        with mock.patch.object(webcore, "client", fake_client):
            r1 = await loop.run_in_executor(None, lambda: webcore.run_async(webcore.ensure_voice_connected(G), timeout=0.05))
            self.assertTrue(webcore.is_pending(r1))
            r2 = await loop.run_in_executor(None, lambda: webcore.run_async(webcore.ensure_voice_connected(G), timeout=0.05))
            self.assertTrue(webcore.is_pending(r2))
            await self.settle(10)
            self.assertEqual(self.a.calls, 1)
            gate.set()
            for _ in range(50):
                await asyncio.sleep(0.01)
                if self.g.voice_client and self.g.voice_client.is_connected() and not player_voice._voice_lock(G).locked():
                    break
        self.assertEqual(self.a.calls, 1)
        self.assertTrue(self.g.voice_client.is_connected())
        self.assertEqual(self.g.leave_signals, 0)


class OldAttemptFails(RaceBase):
    async def test_incident_replay_old_timeout_does_not_kick_new_connection(self):
        """重現事故：第一組卡住 → 失敗；期間進來的加入排隊，之後連上的不會被舊嘗試的錯誤處理踢掉"""
        gate = asyncio.Event()
        self.a.plan = [("hang", gate, ("timeout",)), ("ok",), ("ok",)]
        state.current_voice_channel[G] = {"id": 1, "name": "ch1"}
        with mock.patch.object(webcore.client, "get_guild", return_value=self.g):
            first = asyncio.create_task(player.connect_voice(self.g, self.a, attempts=1))
            await self.settle()
            later = [asyncio.create_task(webcore.ensure_voice_connected(G)),
                     asyncio.create_task(webcore.web_join_voice(G, 1))]
            await self.settle(10)
            self.assertEqual(self.a.calls, 1)
            gate.set()
            with self.assertRaises(asyncio.TimeoutError):
                await first
            res = await asyncio.gather(*later)
        vc = self.g.voice_client
        self.assertIsNotNone(vc, "新連線被踢掉了")
        self.assertTrue(vc.is_connected())
        self.assertIs(self.g.bot_channel, self.a)
        self.assertIs(res[0], vc)
        self.assertEqual(res[1]["status"], "joined")
        self.assertIs(state.voice_clients[G], vc)
        # 舊嘗試失敗送了一次離開；之後的連線成功，沒有再被送離開
        self.assertEqual(self.g.leave_signals, 1)

    async def test_error_handler_only_drops_own_attempt(self):
        """就算 guild 上已經是別的（新的）連線，失敗嘗試也只拆自己建立的那個"""
        before_vc = VC(self.g, self.a)
        newer = VC(self.g, self.a)

        async def hijack(**kw):
            self.a.calls += 1
            mine = VC(self.g, self.a, connected=False)
            self.g.voice_client = mine
            self.a.created.append(mine)
            # 模擬：這次嘗試失敗的同時，登記被換成新連線（例如 discord.py 自己重連）
            self.g.voice_client = newer
            raise asyncio.TimeoutError()
        self.g.voice_client = before_vc
        before_vc.connected = False
        with mock.patch.object(self.a, "connect", hijack):
            with self.assertRaises(asyncio.TimeoutError):
                await player.connect_voice(self.g, self.a, attempts=1)
        mine = self.a.created[0]
        self.assertIs(self.g.voice_client, newer)
        self.assertTrue(newer.is_connected())
        self.assertEqual(newer.cleanups, 0)
        self.assertEqual(newer.disconnects, 0)
        self.assertEqual(before_vc.disconnects, 1)        # 開頭清掉的是已斷線的殘留
        self.assertEqual(self.g.leave_signals, 1, "失敗的嘗試對伺服器送了離開語音，踢掉新連線")
        self.assertEqual(mine.disconnects, 0)

    async def test_force_cleanup_of_replaced_vc_keeps_new_connection(self):
        old = VC(self.g, self.a, connected=False)
        new = VC(self.g, self.a)
        self.g.voice_client = new
        await player_voice._force_cleanup_vc(old)
        self.assertIs(self.g.voice_client, new)
        self.assertEqual(new.cleanups, 0)
        self.assertEqual(old.disconnects, 0, "舊物件的 disconnect 會對整個伺服器送離開語音")
        self.assertEqual(old.cleanups, 0)
        self.assertEqual(self.g.leave_signals, 0)

    async def test_force_cleanup_current_vc_still_disconnects(self):
        cur = VC(self.g, self.a)
        self.g.voice_client = cur
        await player_voice._force_cleanup_vc(cur)
        self.assertIsNone(self.g.voice_client)
        self.assertEqual(cur.disconnects, 1)
        self.assertGreaterEqual(cur.cleanups, 1)

    async def test_force_cleanup_when_nothing_registered(self):
        stale = VC(self.g, self.a, connected=False)
        stale.guild = self.g
        self.g.voice_client = None
        await player_voice._force_cleanup_vc(stale)
        self.assertEqual(stale.disconnects, 1)       # 沒有別人登記 → 照舊拆乾淨

    async def test_retry_after_failure_succeeds(self):
        self.a.plan = [("timeout",), ("ok",)]
        vc = await player.connect_voice(self.g, self.a)
        self.assertEqual(self.a.calls, 2)
        self.assertIs(self.g.voice_client, vc)
        self.assertTrue(vc.is_connected())

    async def test_cancelled_attempt_drops_own_vc(self):
        gate = asyncio.Event()
        self.a.plan = [("hang", gate, ("ok",))]
        t = asyncio.create_task(player.connect_voice(self.g, self.a))
        await self.settle()
        mine = self.g.voice_client
        self.assertIsNotNone(mine)
        t.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await t
        self.assertIsNone(self.g.voice_client)
        self.assertFalse(player_voice._voice_lock(G).locked())
        gate.set()
        vc = await player.connect_voice(self.g, self.a)
        self.assertTrue(vc.is_connected())


class BackgroundReconnect(RaceBase):
    async def test_discarded_vc_runner_cannot_reconnect(self):
        """被丟棄的舊 VoiceClient 背景 _runner：清掉後被取消，不會偷偷再連"""
        old = VC(self.g, self.a, connected=False)
        fired = []

        async def runner():
            try:
                await asyncio.sleep(0.02)
            except asyncio.CancelledError:
                return
            fired.append(True)
            if old._connection.reconnect:            # discord.py：reconnect=True 才自己重連
                self.g.bot_channel = self.a
        runner_task = asyncio.create_task(runner())
        old._connection._runner = runner_task
        conn_task = asyncio.create_task(asyncio.Event().wait())
        old._connection._connector = conn_task
        self.g.voice_client = old
        vc = await player.connect_voice(self.g, self.a)
        await asyncio.sleep(0.05)
        self.assertEqual(fired, [])
        self.assertTrue(runner_task.cancelled())
        self.assertTrue(conn_task.cancelled())
        self.assertFalse(old._connection.reconnect)
        self.assertIs(self.g.voice_client, vc)

    async def test_detached_vc_with_live_runner_is_stopped(self):
        old = VC(self.g, self.a, connected=False)
        runner_task = asyncio.create_task(asyncio.Event().wait())
        old._connection._runner = runner_task
        new = VC(self.g, self.b)
        self.g.voice_client = new
        await player_voice._force_cleanup_vc(old)
        await self.settle()
        self.assertTrue(runner_task.cancelled())
        self.assertIs(self.g.voice_client, new)

    async def test_new_connections_keep_reconnect_true(self):
        """保留 reconnect=True：聽歌中途短暫斷線時 discord.py 仍會自己重連"""
        seen = {}
        orig = self.a.connect

        async def spy(**kw):
            seen.update(kw)
            return await orig(**kw)
        with mock.patch.object(self.a, "connect", spy):
            vc = await player.connect_voice(self.g, self.a)
        self.assertIs(seen.get("reconnect"), True)
        self.assertEqual(seen.get("timeout"), 15)
        self.assertTrue(vc._connection.reconnect)

    async def test_missing_connection_attr_is_safe(self):
        bare = types.SimpleNamespace(guild=self.g, stop=lambda: None,
                                     disconnect=mock.AsyncMock(), cleanup=mock.Mock())
        self.g.voice_client = None
        await player_voice._force_cleanup_vc(bare)
        bare.disconnect.assert_awaited_once()


class NoRegression(RaceBase):
    async def test_normal_connect(self):
        vc = await player.connect_voice(self.g, self.a)
        self.assertTrue(vc.is_connected())
        self.assertIs(state.voice_clients[G], vc)
        self.assertEqual(state.current_voice_channel[G], {"id": 1, "name": "ch1"})
        again = await player.connect_voice(self.g, self.a)
        self.assertIs(again, vc)
        self.assertEqual(self.a.calls, 1)

    async def test_switch_channel(self):
        vc = await player.connect_voice(self.g, self.a)
        moved = await player.connect_voice(self.g, self.b)
        self.assertIs(moved, vc)
        self.assertIs(vc.channel, self.b)
        self.assertEqual(self.b.calls, 0)

    async def test_leave_then_rejoin(self):
        vc = await player.connect_voice(self.g, self.a)
        self.assertTrue(await player.leave_voice(G, self.g))
        self.assertIsNone(self.g.voice_client)
        self.assertNotIn(G, state.voice_clients)
        self.assertTrue(player_voice._was_deliberate(G))
        self.assertIsNone(vc._connection._runner)
        new = await player.connect_voice(self.g, self.a)
        self.assertIsNot(new, vc)
        self.assertTrue(new.is_connected())

    async def test_leave_waits_for_connect_in_progress(self):
        gate = asyncio.Event()
        self.a.plan = [("hang", gate, ("ok",))]
        t = asyncio.create_task(player.connect_voice(self.g, self.a))
        await self.settle()
        lv = asyncio.create_task(player.leave_voice(G, self.g))
        await self.settle()
        self.assertFalse(lv.done(), "離開要等連線流程結束，不能連到一半拆掉")
        gate.set()
        await t
        await lv
        self.assertIsNone(self.g.voice_client)
        self.assertIsNone(self.g.bot_channel)

    async def test_stale_disconnected_vc_is_cleaned(self):
        stale = VC(self.g, self.a, connected=False)
        self.g.voice_client = stale
        state.voice_clients[G] = stale
        vc = await player.connect_voice(self.g, self.a)
        self.assertEqual(stale.disconnects, 1)
        self.assertIs(self.g.voice_client, vc)

    async def test_sleep_then_wake(self):
        vc = await player.connect_voice(self.g, self.a)
        state.queues[G] = [("u", "t")]
        with mock.patch.object(idlesleep, "persist_saved", lambda: None), \
             mock.patch.object(idlesleep, "clear_session", lambda gid: None), \
             mock.patch.object(idlesleep, "_refresh_presence", lambda: None):
            await idlesleep.go_to_sleep(G, self.g)
            self.assertIsNone(self.g.voice_client)
            self.assertIn(G, idlesleep.asleep)
            state.current_voice_channel[G] = {"id": 1, "name": "ch1"}
            with mock.patch.object(webcore.client, "get_guild", return_value=self.g):
                back = await webcore.ensure_voice_connected(G)     # 喚醒：自動回到上次的頻道
        self.assertIsNotNone(back)
        self.assertIsNot(back, vc)
        self.assertTrue(back.is_connected())
        self.assertNotIn(G, idlesleep.asleep)

    async def test_kicked_clears_state(self):
        vc = await player.connect_voice(self.g, self.a)
        state.now_playing[G] = "A"
        state.now_playing_url[G] = "u1"
        vc.connected = False
        self.g.voice_client = None
        with mock.patch.object(idlesleep, "persist_saved", lambda: None), \
             mock.patch.object(idlesleep, "clear_session", lambda gid: None):
            await player_voice.on_self_voice_update(self.g, vs(self.a), vs(None))
        self.assertNotIn(G, state.now_playing)
        self.assertNotIn(G, state.voice_clients)
        self.assertEqual(idlesleep.saved[G]["queue"], [("u1", "A")])

    async def test_self_voice_update_while_connecting_does_not_clear(self):
        """連線嘗試自己失敗送出的離開語音，不會在連線流程進行中被當成被踢而清掉狀態"""
        gate = asyncio.Event()
        self.a.plan = [("hang", gate, ("ok",))]
        state.now_playing[G] = "A"
        t = asyncio.create_task(player.connect_voice(self.g, self.a))
        await self.settle()
        with mock.patch.object(idlesleep, "persist_saved", lambda: None), \
             mock.patch.object(idlesleep, "clear_session", lambda gid: None):
            await player_voice.on_self_voice_update(self.g, vs(self.a), vs(None))
        self.assertEqual(state.now_playing.get(G), "A")
        gate.set()
        vc = await t
        self.assertTrue(vc.is_connected())

    async def test_self_voice_update_after_reconnect_ignored(self):
        await player.connect_voice(self.g, self.a)
        state.now_playing[G] = "A"
        await player_voice.on_self_voice_update(self.g, vs(self.a), vs(None))
        self.assertEqual(state.now_playing.get(G), "A")

    async def test_locks_are_per_guild_and_per_loop(self):
        l1 = player_voice._voice_lock(G)
        self.assertIs(l1, player_voice._voice_lock(G))
        self.assertIsNot(l1, player_voice._voice_lock(G + 1))
        other = Guild(G + 1)
        oc = Channel(5, other)
        gate = asyncio.Event()
        self.a.plan = [("hang", gate, ("ok",))]
        t = asyncio.create_task(player.connect_voice(self.g, self.a))
        await self.settle()
        vc = await asyncio.wait_for(player.connect_voice(other, oc), 1)   # 別的伺服器不被擋住
        self.assertTrue(vc.is_connected())
        gate.set()
        await t
        for d in (state.voice_clients, state.current_voice_channel):
            d.pop(G + 1, None)


class LockAcrossLoops(unittest.TestCase):
    def test_lock_recreated_for_new_loop(self):
        async def get():
            lk = player_voice._voice_lock(G)
            async with lk:
                pass
            return lk
        a = asyncio.run(get())
        b = asyncio.run(get())          # 舊版若沿用綁在舊迴圈的鎖，這裡可能 RuntimeError
        self.assertIsNot(a, b)


if __name__ == "__main__":
    unittest.main()
