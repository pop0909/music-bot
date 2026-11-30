"""YouTube cookies 失效 → 私訊擁有者一次（確認、6 小時去重、恢復通知）：musicbot/cookiewatch.py"""
import asyncio
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from musicbot import cookiewatch, selfcheck, ytdl, alerts, prefetch  # noqa: E402

BOT = "ERROR: [youtube] abc: Sign in to confirm you’re not a bot. Use --cookies-from-browser or --cookies"
AGE = "ERROR: [youtube] abc: Sign in to confirm your age. This video may be inappropriate for some users."
INVALID = "WARNING: [youtube] The provided YouTube account cookies are no longer valid."


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        cookiewatch._reset_for_tests()
        self.addCleanup(cookiewatch._reset_for_tests)
        self.sent = []
        self.probe_result = None           # None = 成功；例外 = 失敗
        self.probes = 0

        def probe():
            self.probes += 1
            if self.probe_result is not None:
                raise self.probe_result
        p = [mock.patch.object(selfcheck, "STATE_FILE", os.path.join(self.tmp, "selfcheck.json")),
             mock.patch.object(cookiewatch, "send", lambda t: self.sent.append(t) or True),
             mock.patch.object(cookiewatch, "probe", probe),
             mock.patch.object(ytdl, "cookies_configured", lambda: True)]
        for x in p:
            x.start(); self.addCleanup(x.stop)
        cookiewatch._active[0] = True

    def wait_probe(self):
        for t in list(threading.enumerate()):
            if t.name == "cookiewatch-confirm":
                t.join(5)

    def rec(self):
        return selfcheck._load_state().get("cookie_health") or {}


class Classify(Base):
    def test_classify(self):
        self.assertEqual(cookiewatch.classify(Exception(BOT)), "bot_check")
        self.assertEqual(cookiewatch.classify(INVALID), "cookies_invalid")
        self.assertIsNone(cookiewatch.classify(Exception(AGE)))         # 年齡限制是單一影片的問題
        self.assertIsNone(cookiewatch.classify(Exception("HTTP Error 403: Forbidden")))
        self.assertIsNone(cookiewatch.classify(None))

    def test_age_gate_is_not_bot_check_anymore(self):
        """以前「Sign in to confirm your age」被當成機器人驗證 → 整個暫停播放；現在照一般失敗（顯示年齡限制）"""
        self.assertFalse(ytdl.is_bot_check(AGE))
        self.assertTrue(ytdl.is_bot_check(BOT))
        self.assertIn("年齡限制", ytdl.friendly_error(Exception(AGE), "播放 x"))


class Detect(Base):
    def test_single_failure_confirmed_by_probe_dms_once(self):
        self.probe_result = Exception(BOT)
        cookiewatch.report_failure(Exception(BOT), "播放 A")
        self.wait_probe()
        self.assertEqual(self.probes, 1)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("cookies 可能失效", self.sent[0])
        self.assertIn("每 6 小時", self.sent[0])
        self.assertTrue(cookiewatch.is_bad())
        self.assertTrue(self.rec()["bad"])

    def test_single_transient_failure_probe_ok_no_dm(self):
        cookiewatch.report_failure(Exception(BOT), "播放 A")
        self.wait_probe()
        self.assertEqual(self.probes, 1)
        self.assertEqual(self.sent, [])
        self.assertFalse(cookiewatch.is_bad())

    def test_probe_other_error_no_dm(self):
        self.probe_result = Exception("timed out")
        cookiewatch.report_failure(Exception(BOT), "播放 A")
        self.wait_probe()
        self.assertEqual(self.sent, [])

    def test_three_failures_within_window_confirm_without_probe(self):
        with mock.patch.object(cookiewatch, "_probing", [True]):     # 第一次的確認還在跑
            cookiewatch.report_failure(Exception(BOT), "播放 A")
            cookiewatch.report_failure(Exception(BOT), "播放 B")
            self.assertEqual(self.sent, [])                            # 同一首重試兩次不算
            cookiewatch.report_failure(Exception(BOT), "播放 C")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("播放 C", self.sent[0])

    def test_probe_ok_resets_count(self):
        cookiewatch.report_failure(Exception(BOT), "A"); self.wait_probe()
        cookiewatch.report_failure(Exception(BOT), "B"); self.wait_probe()
        cookiewatch.report_failure(Exception(BOT), "C"); self.wait_probe()
        self.assertEqual(self.sent, [])                                 # 每次確認都正常 → 不私訊
        self.assertEqual(self.probes, 3)

    def test_same_exception_counted_once(self):
        e = Exception(BOT)
        with mock.patch.object(cookiewatch, "_probing", [True]):
            cookiewatch.report_failure(e, "a")
            cookiewatch.report_failure(e, "a again")                   # 同一個例外從兩層回報
        self.assertEqual(self.sent, [])

    def test_confirmed_flag_skips_probe(self):
        cookiewatch.report_failure(Exception(BOT), "每日自我檢查", confirmed=True)
        self.assertEqual(self.probes, 0)
        self.assertEqual(len(self.sent), 1)

    def test_dedupe_6h_while_bad(self):
        t0 = 1_800_000_000
        cookiewatch._mark_bad("bot_check", "a", now=t0)
        for i in range(20):
            cookiewatch._mark_bad("bot_check", f"b{i}", now=t0 + 60 * i)
        self.assertEqual(len(self.sent), 1)
        cookiewatch._mark_bad("bot_check", "c", now=t0 + cookiewatch.REPEAT + 1)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("仍未恢復", self.sent[1])
        self.assertEqual(self.rec()["alerts"], 2)

    def test_not_ready_send_retried_later(self):
        t0 = 1_800_000_000
        with mock.patch.object(cookiewatch, "send", lambda t: False):
            cookiewatch._mark_bad("bot_check", "a", now=t0)
        self.assertEqual(self.rec()["last_alert"], 0)
        cookiewatch._mark_bad("bot_check", "b", now=t0 + 60)          # 下一次就補送
        self.assertEqual(len(self.sent), 1)

    def test_inactive_before_start_no_network_no_file(self):
        cookiewatch._active[0] = False
        cookiewatch.report_failure(Exception(BOT), "啟動時預先解析")
        self.wait_probe()
        self.assertEqual((self.probes, self.sent), (0, []))
        self.assertFalse(os.path.exists(selfcheck.STATE_FILE))
        self.assertEqual(len(cookiewatch._pending), 1)

    def test_pending_failure_processed_on_start(self):
        cookiewatch._active[0] = False
        cookiewatch.report_failure(Exception(BOT), "恢復語音", confirmed=True)

        async def go():
            with mock.patch.object(cookiewatch, "_loop", mock.AsyncMock()):
                cookiewatch.start()
        asyncio.run(go())
        self.assertEqual(len(self.sent), 1)
        self.assertIn("啟動時", self.sent[0])


class Recovery(Base):
    def test_success_after_alert_sends_recovery_once(self):
        cookiewatch._mark_bad("bot_check", "a", now=time.time() - 3700)
        self.assertTrue(cookiewatch.report_success("解析 https://www.youtube.com/watch?v=x"))
        self.assertEqual(len(self.sent), 2)
        self.assertIn("已恢復", self.sent[1])
        self.assertIn("小時", self.sent[1])
        self.assertFalse(cookiewatch.is_bad())
        self.assertFalse(cookiewatch.report_success("again"))          # 不重複
        self.assertEqual(len(self.sent), 2)

    def test_recovery_without_alert_is_silent(self):
        with mock.patch.object(cookiewatch, "send", lambda t: False):
            cookiewatch._mark_bad("bot_check", "a")                    # 失效私訊沒送出去
        self.assertFalse(cookiewatch.report_success("ok"))
        self.assertEqual(self.sent, [])
        self.assertFalse(cookiewatch.is_bad())

    def test_flapping_does_not_spam(self):
        t0 = time.time()
        cookiewatch._mark_bad("bot_check", "a", now=t0)
        cookiewatch._recover("ok", now=t0 + 60)
        cookiewatch._mark_bad("bot_check", "again", now=t0 + 120)      # 2 分鐘後又失效
        self.assertEqual(len(self.sent), 2)                             # 失效 + 恢復，第二次失效先不私訊
        cookiewatch._mark_bad("bot_check", "still", now=t0 + cookiewatch.FLAP_GAP + 1)
        self.assertEqual(len(self.sent), 3)

    def test_state_survives_restart(self):
        cookiewatch._mark_bad("bot_check", "a")
        cookiewatch._reset_for_tests(); cookiewatch._active[0] = True    # 模擬重啟
        self.assertTrue(cookiewatch.is_bad())
        cookiewatch._mark_bad("bot_check", "after restart")
        self.assertEqual(len(self.sent), 1)                              # 6 小時內不重發


class Periodic(Base):
    def test_probe_every_30min_while_bad_then_recovers(self):
        t0 = time.time()
        cookiewatch._mark_bad("bot_check", "a", now=t0)
        self.probe_result = Exception(BOT)
        self.assertTrue(asyncio.run(cookiewatch.check_once(now=t0 + 60)))
        self.assertFalse(asyncio.run(cookiewatch.check_once(now=t0 + 120)))     # 30 分鐘內不再試
        self.assertTrue(cookiewatch.is_bad())
        self.probe_result = None
        self.assertTrue(asyncio.run(cookiewatch.check_once(now=t0 + 60 + cookiewatch.PROBE_EVERY)))
        self.assertFalse(cookiewatch.is_bad())
        self.assertIn("已恢復", self.sent[-1])
        self.assertEqual(self.probes, 2)

    def test_no_probe_when_healthy(self):
        self.assertFalse(asyncio.run(cookiewatch.check_once()))
        self.assertEqual(self.probes, 0)

    def test_master_reexport_probes_immediately(self):
        t0 = time.time()
        sig = [(1.0, 100)]
        with mock.patch.object(cookiewatch, "_master_signature", lambda: sig[0]), \
                mock.patch.object(selfcheck, "check_cookies", return_value=[]):
            cookiewatch._mark_bad("bot_check", "a", now=t0)
            self.probe_result = Exception(BOT)
            asyncio.run(cookiewatch.check_once(now=t0 + 60))           # 第一次試：仍被擋
            self.probe_result = None
            self.assertFalse(asyncio.run(cookiewatch.check_once(now=t0 + 120)))
            sig[0] = (2.0, 120)                                          # 重新匯出
            self.assertTrue(asyncio.run(cookiewatch.check_once(now=t0 + 180)))
        self.assertFalse(cookiewatch.is_bad())

    def test_master_change_without_login_info_notifies(self):
        sig = [(1.0, 100)]
        with mock.patch.object(cookiewatch, "_master_signature", lambda: sig[0]), \
                mock.patch.object(selfcheck, "check_cookies",
                                  return_value=[("cookies_no_login_info", "沒有 LOGIN_INFO")]), \
                mock.patch.object(selfcheck, "notify") as nt:
            asyncio.run(cookiewatch.check_once())
            nt.assert_not_called()
            sig[0] = (2.0, 90)
            asyncio.run(cookiewatch.check_once())
        nt.assert_called_once()
        self.assertEqual(nt.call_args.args[0][0][0], "cookies_no_login_info")

    def test_reminder_every_6h_from_loop(self):
        t0 = time.time()
        cookiewatch._mark_bad("bot_check", "a", now=t0)
        with selfcheck._lock:
            st = selfcheck._load_state(); st["cookie_health"]["last_probe"] = t0 + cookiewatch.REPEAT
            selfcheck._save_state(st)
        asyncio.run(cookiewatch.check_once(now=t0 + cookiewatch.REPEAT + 5))
        self.assertEqual(len(self.sent), 2)


class Wiring(Base):
    def test_extract_stream_reports_failure_and_success(self):
        class YDL:
            def __init__(self, *a, **k): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def extract_info(self, url, download=False):
                if "bad" in url:
                    raise Exception(BOT)
                return {"url": "https://x.googlevideo.com/v", "id": "abcdefghijk"}
        with mock.patch.object(prefetch.yt_dlp, "YoutubeDL", YDL), \
                mock.patch.object(cookiewatch, "report_failure") as rf, \
                mock.patch.object(cookiewatch, "report_success") as rs:
            with self.assertRaises(Exception):
                prefetch.extract_stream("https://www.youtube.com/watch?v=bad")
            prefetch.extract_stream("https://www.youtube.com/watch?v=good")
            prefetch.extract_stream("https://soundcloud.com/a/b")         # 非 YouTube 成功不算恢復
        rf.assert_called_once()
        self.assertEqual(rs.call_count, 1)

    def test_note_error_routes_bot_check(self):
        with mock.patch.object(cookiewatch, "report_failure") as rf, mock.patch.object(alerts, "alert") as al:
            alerts.note_error(Exception(BOT), "搜尋")
            alerts.note_error(Exception(AGE), "播放")
        rf.assert_called_once()
        al.assert_not_called()

    def test_started_on_ready(self):
        src = open(os.path.join(ROOT, "musicbot", "bot.py"), encoding="utf-8").read()
        self.assertIn("cookiewatch.start()", src)
        # 只用 build_opts 的執行時複本解析（selfcheck._resolve_test → prefetch.extract_stream），不碰主檔
        cw = open(os.path.join(ROOT, "musicbot", "cookiewatch.py"), encoding="utf-8").read()
        self.assertNotIn("cookiefile", cw)
        self.assertNotIn('open(', cw)


if __name__ == "__main__":
    unittest.main()
