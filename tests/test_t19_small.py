"""t19 第三批小項：HEAD /login 不算登入失敗、discord.py 不重複掛 log handler、匯入執行緒數。
執行：python -m unittest discover -s tests -p "test_t19_small.py"
"""
import inspect
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from musicbot import bot, importer, state, webauth, discordauth  # noqa: E402
from test_webauth import Base, HOST  # noqa: E402


class HeadLogin(Base):
    def test_head_login_no_fail_count(self):
        for enabled in (False, True):
            with mock.patch.object(discordauth, "enabled", return_value=enabled):
                for _ in range(8):
                    r = self.c.open("/login", method="HEAD", headers={"Host": HOST, "CF-Connecting-IP": "9.9.9.9"})
                    self.assertEqual(r.status_code, 200, enabled)
        self.assertNotIn("9.9.9.9", webauth._fails)
        self.assertFalse(webauth.locked_for("9.9.9.9"))


class LogHandler(unittest.TestCase):
    def test_run_without_extra_handler(self):
        with mock.patch.object(bot.client, "run") as run:
            bot.run()
        self.assertIn("log_handler", run.call_args.kwargs)
        self.assertIsNone(run.call_args.kwargs["log_handler"])


class ImportWorkers(unittest.TestCase):
    def tearDown(self):
        state.is_playing_state.pop(31337, None)

    def test_defaults_and_playing_cap(self):
        with mock.patch.dict(os.environ, {"IMPORT_WORKERS": ""}):
            os.environ.pop("IMPORT_WORKERS")
            with mock.patch.dict(state.is_playing_state, {}, clear=True):
                self.assertEqual(importer.import_workers(), 3)
                state.is_playing_state[31337] = True
                self.assertEqual(importer.import_workers(), 2)
        with mock.patch.dict(os.environ, {"IMPORT_WORKERS": "99"}), mock.patch.dict(state.is_playing_state, {}, clear=True):
            self.assertEqual(importer.import_workers(), 6)
        with mock.patch.dict(os.environ, {"IMPORT_WORKERS": "bad"}), mock.patch.dict(state.is_playing_state, {}, clear=True):
            self.assertEqual(importer.import_workers(), 3)

    def test_used_by_spotify_search(self):
        self.assertIn("max_workers=import_workers()", inspect.getsource(importer))


if __name__ == "__main__":
    unittest.main()


class SystemOwnerOnly(Base):
    def test_friend_sees_only_public_fields(self):
        from musicbot import webapi, sysinfo
        fake = {"uptime": 5, "latency_ms": 40, "voice_latency_ms": 20, "ready": True, "guilds": 1, "voice": 1,
                "playing": 1, "ytdlp": "2026.11", "ffmpeg": {"ok": True, "version": "7"}, "python": "3.14",
                "systemd": True, "update": {"result": {"detail": "pip stderr"}}, "cpu": 3, "mem_used": 1,
                "mem_total": 2, "proc_rss": 1,
                "cookies": {"configured": True, "session_ok": True, "warning": "w", "expiry": {"days_left": 3}}}
        m, tok = self.friend("阿華")
        self.login(tok)
        with mock.patch.object(sysinfo, "status", lambda gid=None: {**fake, "cookies": dict(fake["cookies"])}):
            d = self.get("/api/system").get_json()
            self.assertEqual(set(d), set(webapi.flask_app.view_functions["api_system"].__globals__["SYSTEM_PUBLIC_FIELDS"]) | {"cookies"})
            self.assertEqual(d["cookies"], {"configured": True, "session_ok": True})
            html = self.get("/").get_data(as_text=True)
            self.assertNotIn('data-k="ytdlp"', html)
            self.assertNotIn('data-k="cpu"', html)
            c2 = self.client()
            self.login(__import__("test_webauth").OWN, c=c2)
            d = self.get("/api/system", c=c2).get_json()
            self.assertEqual(d["ytdlp"], "2026.11")
            self.assertIn("expiry", d["cookies"])
            self.assertIn('data-k="ytdlp"', self.get("/", c=c2).get_data(as_text=True))


class WebHostDefault(unittest.TestCase):
    def test_default_localhost(self):
        import importlib
        from musicbot import config
        with mock.patch.dict(os.environ, {"WEB_HOST": ""}):
            importlib.reload(config)
            self.assertEqual(config.WEB_HOST, "127.0.0.1")
        with mock.patch.dict(os.environ, {"WEB_HOST": "0.0.0.0"}):
            importlib.reload(config)
            self.assertEqual(config.WEB_HOST, "0.0.0.0")
        importlib.reload(config)
