"""閒置記憶體（musicbot/memtrim.py）：arena 上限、閒置修剪時機、非 glibc 平台不出錯"""
import asyncio
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from musicbot import memtrim  # noqa: E402


class FakeLibc:
    def __init__(self):
        self.calls = []

    def mallopt(self, opt, val):
        self.calls.append(("mallopt", opt, val))
        return 1

    def malloc_trim(self, pad):
        self.calls.append(("malloc_trim", pad))
        return 1


class MemTrimTest(unittest.TestCase):
    def setUp(self):
        self.lib = FakeLibc()
        p = [mock.patch.object(memtrim, "_libc", [self.lib, True]),
             mock.patch.dict(memtrim._state, {"arena_max": None, "last_trim": 0.0, "was_idle": False,
                                              "trims": 0, "last_freed_kb": None})]
        for x in p:
            x.start(); self.addCleanup(x.stop)
        env = mock.patch.dict(os.environ)
        env.start(); self.addCleanup(env.stop)
        os.environ.pop("MALLOC_ARENA_MAX", None)
        os.environ.pop("MEM_ARENA_MAX", None)

    def test_configure_default_two_arenas(self):
        self.assertEqual(memtrim.configure(), 2)
        self.assertEqual(self.lib.calls, [("mallopt", memtrim.M_ARENA_MAX, 2)])

    def test_configure_env_override_and_off(self):
        os.environ["MEM_ARENA_MAX"] = "4"
        self.assertEqual(memtrim.configure(), 4)
        self.lib.calls.clear()
        for off in ("0", "off"):
            os.environ["MEM_ARENA_MAX"] = off
            self.assertIsNone(memtrim.configure())
        self.assertEqual(self.lib.calls, [])

    def test_bad_env_falls_back_to_default(self):
        os.environ["MEM_ARENA_MAX"] = "abc"
        with self.assertLogs(memtrim.log, "WARNING"):
            self.assertEqual(memtrim.configure(), 2)

    def test_respects_systemd_malloc_arena_max(self):
        os.environ["MALLOC_ARENA_MAX"] = "1"
        self.assertIsNone(memtrim.configure())
        self.assertEqual(self.lib.calls, [])
        self.assertEqual(memtrim.status()["arena_max"], "env")

    def test_non_glibc_is_noop(self):
        with mock.patch.object(memtrim, "_libc", [None, True]):
            self.assertIsNone(memtrim.configure())
            memtrim.trim()                     # 不會丟例外（只有 gc）

    def test_trim_calls_gc_and_malloc_trim(self):
        with mock.patch.object(memtrim.gc, "collect") as gc_collect, \
                mock.patch.object(memtrim, "rss_kb", side_effect=[90000, 70000]):
            freed = memtrim.trim()
        gc_collect.assert_called_once()
        self.assertIn(("malloc_trim", 0), self.lib.calls)
        self.assertEqual(freed, 20000)
        self.assertEqual(memtrim.status()["trims"], 1)

    def test_due_only_when_idle(self):
        self.assertFalse(memtrim.due(False, now=1000))           # 在播：不修剪
        self.assertTrue(memtrim.due(True, now=1001))             # 剛進入閒置：馬上修剪一次
        memtrim._state["last_trim"] = 1001
        self.assertFalse(memtrim.due(True, now=1001 + 60))       # 持續閒置：10 分鐘內不重複
        self.assertTrue(memtrim.due(True, now=1001 + memtrim.TRIM_EVERY))
        memtrim._state["last_trim"] = 1001 + memtrim.TRIM_EVERY
        self.assertFalse(memtrim.due(False, now=5000))           # 又開始播
        self.assertTrue(memtrim.due(True, now=5001))             # 再次閒置：馬上修剪

    def test_check_once_never_trims_while_playing(self):
        with mock.patch.object(memtrim, "_idle", return_value=False), \
                mock.patch.object(memtrim, "trim") as t:
            self.assertIsNone(asyncio.run(memtrim.check_once(now=1000)))
        t.assert_not_called()

    def test_check_once_trims_in_executor_when_idle(self):
        with mock.patch.object(memtrim, "_idle", return_value=True), \
                mock.patch.object(memtrim, "trim", return_value=4096) as t, \
                self.assertLogs(memtrim.log, "INFO") as cm:
            self.assertEqual(asyncio.run(memtrim.check_once(now=1000)), 4096)
        t.assert_called_once()
        self.assertIn("閒置修剪", "\n".join(cm.output))

    @unittest.skipUnless(sys.platform.startswith("linux"), "glibc only")
    def test_real_glibc_trim_runs(self):
        with mock.patch.object(memtrim, "_libc", [None, False]):
            lib = memtrim._glibc()
            if lib is None:
                self.skipTest("not glibc")
            junk = [bytearray(64 * 1024) for _ in range(200)]    # ~12 MB 經 malloc（> pymalloc 上限）
            del junk
            self.assertIsNotNone(memtrim.trim())

    def test_wired_into_startup(self):
        main = open(os.path.join(ROOT, "main.py"), encoding="utf-8").read()
        # configure 要在 import discord / 開執行緒之前
        self.assertLess(main.index("_memtrim.configure()"), main.index("from musicbot.bot import"))
        bot = open(os.path.join(ROOT, "musicbot", "bot.py"), encoding="utf-8").read()
        self.assertIn("memtrim.start()", bot)


if __name__ == "__main__":
    unittest.main()
