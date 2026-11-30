"""t19 第三批：休眠佇列存檔、jsonfile 原子寫入、測試不連外網。
執行：python -m unittest discover -s tests -p "test_t19_persist.py"
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from musicbot import idlesleep, jsonfile, testguard, alerts  # noqa: E402

G = 9191


class SleepPersist(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = mock.patch.object(idlesleep, "SAVED_FILE", os.path.join(self.d, "sleep_saved.json"))
        self.p.start()
        idlesleep.saved.clear()

    def tearDown(self):
        self.p.stop(); idlesleep.saved.clear()

    def test_roundtrip_after_restart(self):
        idlesleep.saved[G] = {"queue": [("u1", "A"), ("u2", "B")], "position": 42.5, "ts": time.time(),
                              "loop_mode": "all", "channel": {"id": 5, "name": "c"}}
        idlesleep.persist_saved()
        idlesleep.saved.clear()                    # 模擬重啟
        self.assertEqual(idlesleep.load_saved(), 1)
        s = idlesleep.saved[G]
        self.assertEqual(s["queue"], [("u1", "A"), ("u2", "B")])
        self.assertEqual(s["position"], 42.5)
        self.assertEqual(s["loop_mode"], "all")
        self.assertEqual(idlesleep.saved_info(G)["count"], 2)

    def test_expired_and_garbage_skipped(self):
        data = {"v": 1, "guilds": {str(G): {"queue": [["u", "t"]], "ts": time.time() - idlesleep.SAVE_TTL - 5},
                                   "x": {"queue": [], "ts": "bad"}, "12": "junk",
                                   "13": {"queue": [[1, 2], ["ok", "T"]], "ts": time.time(), "loop_mode": "evil"}}}
        with open(idlesleep.SAVED_FILE, "w") as f:
            json.dump(data, f)
        self.assertEqual(idlesleep.load_saved(), 1)
        self.assertNotIn(G, idlesleep.saved)
        self.assertEqual(idlesleep.saved[13]["queue"], [("ok", "T")])
        self.assertIsNone(idlesleep.saved[13]["loop_mode"])

    def test_corrupt_file_ignored(self):
        with open(idlesleep.SAVED_FILE, "w") as f:
            f.write("{half")
        self.assertEqual(idlesleep.load_saved(), 0)

    def test_saved_info_expiry_rewrites_file(self):
        idlesleep.saved[G] = {"queue": [("u", "t")], "position": 0, "ts": time.time() - idlesleep.SAVE_TTL - 1, "channel": {}}
        idlesleep.persist_saved()
        idlesleep.saved_info(G)
        with open(idlesleep.SAVED_FILE) as f:
            self.assertEqual(json.load(f)["guilds"], {})

    def test_default_path_redirected_in_tests(self):
        # 測試期間預設路徑導到暫存資料夾（不會寫進專案的 data/）
        self.assertIn("musicbot-test-", os.environ.get("MUSICBOT_SLEEP_FILE", ""))


class AtomicWrite(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.f = os.path.join(self.d, "x.json")

    def test_no_tmp_left_and_fsync(self):
        with mock.patch.object(jsonfile.os, "fsync", wraps=os.fsync) as fs:
            jsonfile.write_atomic(self.f, {"a": 1})
        self.assertGreaterEqual(fs.call_count, 1)
        self.assertEqual(os.listdir(self.d), ["x.json"])
        with open(self.f) as f:
            self.assertEqual(json.load(f), {"a": 1})

    def test_failure_keeps_old_and_cleans_tmp(self):
        jsonfile.write_atomic(self.f, {"a": 1})
        with self.assertRaises(TypeError):
            jsonfile.write_atomic(self.f, {"a": object()})
        self.assertEqual(os.listdir(self.d), ["x.json"])
        with open(self.f) as f:
            self.assertEqual(json.load(f), {"a": 1})

    @unittest.skipUnless(os.name == "posix", "POSIX 權限")
    def test_modes(self):
        jsonfile.write_atomic(self.f, {}, private=True)
        self.assertEqual(os.stat(self.f).st_mode & 0o777, 0o600)
        jsonfile.write_atomic(self.f, {})
        self.assertEqual(os.stat(self.f).st_mode & 0o777, 0o644)

    @unittest.skipUnless(os.name == "posix", "Windows 的 os.replace 遇到同時開啟會 PermissionError（正式環境是 Linux）")
    def test_concurrent_writers_unique_tmp(self):
        errs = []

        def w(i):
            try:
                for _ in range(30):
                    jsonfile.write_atomic(self.f, {"i": i, "pad": "x" * 2000})
            except Exception as e:
                errs.append(e)
        ts = [threading.Thread(target=w, args=(i,)) for i in range(4)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(errs, [])
        with open(self.f) as f:
            self.assertIn(json.load(f)["i"], range(4))
        self.assertEqual(os.listdir(self.d), ["x.json"])

    def test_clear_session_atomic(self):
        with open(self.f, "w") as f:
            json.dump({"ts": 1, "guilds": {str(G): {}, "2": {}}}, f)
        with mock.patch.object(idlesleep, "SESSION_FILE", self.f), \
             mock.patch("musicbot.jsonfile.write_atomic", wraps=jsonfile.write_atomic) as wa:
            idlesleep.clear_session(G)
        wa.assert_called_once()
        with open(self.f) as f:
            self.assertEqual(json.load(f)["guilds"], {"2": {}})

    def test_alerts_exit_atomic(self):
        with mock.patch.object(alerts, "EXIT_FILE", self.f), \
             mock.patch("musicbot.jsonfile.write_atomic", wraps=jsonfile.write_atomic) as wa:
            alerts._write_exit({"clean": True})
        wa.assert_called_once()


class Offline(unittest.TestCase):
    def test_external_blocked_local_allowed(self):
        with self.assertRaises(OSError):
            socket.create_connection(("example.com", 80), timeout=1)
        with self.assertRaises(OSError):
            s = socket.socket()
            try:
                s.connect(("93.184.216.34", 80))
            finally:
                s.close()
        srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
        try:
            c = socket.create_connection(srv.getsockname(), timeout=1)
            c.close()
        finally:
            srv.close()

    def test_enabled_only_in_tests(self):
        with mock.patch.dict(os.environ, {"MUSICBOT_OFFLINE_TESTS": "0"}):
            self.assertFalse(testguard.enabled_by_env())
        self.assertTrue(testguard.enabled_by_env())


if __name__ == "__main__":
    unittest.main()
