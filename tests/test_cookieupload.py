"""網頁面板上傳 YouTube cookies（musicbot/cookieupload.py + webapi_cookies.py）：
只有擁有者、同源、大小 / 頻率限制、格式檢查、用暫存複本實測、原子換上、熱更新、恢復通知、不外洩任何值"""
import glob
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))

from musicbot import cookieupload, cookiewatch, ytdl, selfcheck, webauth  # noqa: E402
import test_webauth as TW  # noqa: E402

SECRET = "SECRETVALUE-do-not-leak-1234567890"
FUTURE = int(time.time()) + 300 * 86400


def cookie_file(login=True, exp=FUTURE, header="# Netscape HTTP Cookie File", crlf=False, extra=""):
    rows = [header, "",
            f".youtube.com\tTRUE\t/\tTRUE\t{exp}\tSID\t{SECRET}-sid",
            f"#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t{exp}\t__Secure-1PSID\t{SECRET}-psid",
            f".google.com\tTRUE\t/\tFALSE\t{exp}\tNID\t{SECRET}-nid"]
    if login:
        rows.append(f".youtube.com\tTRUE\t/\tTRUE\t{exp}\tLOGIN_INFO\t{SECRET}-login")
    t = ("\r\n" if crlf else "\n").join(rows) + "\n" + extra
    return t.encode("utf-8")


class Fixture(unittest.TestCase):
    def assertMode0600(self, mode):
        # Windows 沒有 POSIX 權限位元（chmod 只能設唯讀，讀回來是 0o666）→ 只在 POSIX 檢查
        if os.name == "nt":
            return
        self.assertEqual(mode, 0o600)

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.master = os.path.join(self.dir, "cookies.txt")
        with open(self.master, "wb") as f:
            f.write(cookie_file(login=False))
        os.chmod(self.master, 0o600)
        self.tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmpdir, True)
        self.tested = []
        self.resolve_err = None

        def fake_resolve(path):
            st = os.stat(path)
            with open(path, encoding="utf-8") as f:
                self.tested.append((path, stat.S_IMODE(st.st_mode), f.read()))
            if self.resolve_err:
                raise self.resolve_err
        p = [mock.patch.dict(os.environ, {"YTDLP_COOKIES": self.master}),
             mock.patch.object(selfcheck, "STATE_FILE", os.path.join(self.dir, "selfcheck.json")),
             mock.patch.object(cookieupload, "test_resolve", fake_resolve),
             mock.patch.object(cookieupload.tempfile, "tempdir", self.tmpdir),
             mock.patch.object(cookiewatch, "send", lambda t: True)]
        for x in p:
            x.start(); self.addCleanup(x.stop)
        cookieupload._reset_for_tests()
        cookiewatch._reset_for_tests()
        self.addCleanup(cookiewatch._reset_for_tests)
        ytdl.reset_cookie_runtime()
        self.addCleanup(ytdl.reset_cookie_runtime)

    def wait_job(self):
        for _ in range(500):
            j = cookieupload.job_status()
            if not j["running"]:
                return j
            time.sleep(0.01)
        self.fail("job did not finish")

    def master_text(self):
        with open(self.master, encoding="utf-8") as f:
            return f.read()


class Validate(Fixture):
    def test_good_file(self):
        text, s = cookieupload.validate(cookie_file())
        self.assertTrue(s["login_info"])
        self.assertEqual(s["youtube_rows"], 3)
        self.assertEqual(s["rows"], 4)
        self.assertTrue(text.startswith("# Netscape HTTP Cookie File\n"))
        self.assertNotIn(SECRET, json.dumps(s))                   # 摘要不含值

    def test_missing_login_info_rejected_unless_forced(self):
        with self.assertRaises(cookieupload.Invalid) as c:
            cookieupload.validate(cookie_file(login=False))
        self.assertEqual(c.exception.code, "no_login_info")
        self.assertTrue(c.exception.forceable)
        self.assertIn("LOGIN_INFO", str(c.exception))
        cookieupload.validate(cookie_file(login=False), force=True)

    def test_not_netscape(self):
        for raw in (b"hello world\nfoo=bar\n", b'[{"name":"SID","value":"x"}]', "SID=1; LOGIN_INFO=2"):
            with self.assertRaises(cookieupload.Invalid) as c:
                cookieupload.validate(raw)
            self.assertEqual(c.exception.code, "not_netscape")

    def test_spaces_instead_of_tabs(self):
        raw = cookie_file().replace(b"\t", b" ")
        with self.assertRaises(cookieupload.Invalid):
            cookieupload.validate(raw)

    def test_no_youtube(self):
        raw = f".google.com\tTRUE\t/\tFALSE\t{FUTURE}\tLOGIN_INFO\tx\n".encode()
        with self.assertRaises(cookieupload.Invalid) as c:
            cookieupload.validate(raw)
        self.assertEqual(c.exception.code, "no_youtube")

    def test_size_and_binary(self):
        with self.assertRaises(cookieupload.Invalid) as c:
            cookieupload.validate(cookie_file() + b"#" * cookieupload.MAX_BYTES)
        self.assertEqual(c.exception.code, "too_large")
        with self.assertRaises(cookieupload.Invalid) as c:
            cookieupload.validate(b"\x00\x01\x02")
        self.assertEqual(c.exception.code, "not_text")
        with self.assertRaises(cookieupload.Invalid):
            cookieupload.validate(b"\xff\xfe\xfa")

    def test_expired_login_info(self):
        with self.assertRaises(cookieupload.Invalid) as c:
            cookieupload.validate(cookie_file(exp=int(time.time()) - 10))
        self.assertEqual(c.exception.code, "expired")

    def test_crlf_bom_and_ytdlp_header_normalized(self):
        raw = b"\xef\xbb\xbf" + cookie_file(header="# Netscape HTTP Cookie File\n# This file is generated by yt-dlp.  Do not edit.", crlf=True)
        text, _ = cookieupload.validate(raw)
        self.assertNotIn("\r", text)
        self.assertNotIn("generated by yt-dlp", text)
        self.assertIn(f"LOGIN_INFO\t{SECRET}-login", text)          # cookie 本身原封不動
        self.assertIn("#HttpOnly_.youtube.com", text)


class Replace(Fixture):
    def test_atomic_replace_0600_no_leftovers(self):
        os.chmod(self.master, 0o644)
        cookieupload.replace_master("# Netscape HTTP Cookie File\nnew\n", self.master)
        self.assertEqual(self.master_text(), "# Netscape HTTP Cookie File\nnew\n")
        self.assertMode0600(stat.S_IMODE(os.stat(self.master).st_mode))
        self.assertEqual(os.listdir(self.dir), ["cookies.txt"])

    def test_failed_replace_keeps_master(self):
        before = self.master_text()
        with mock.patch.object(cookieupload.os, "replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                cookieupload.replace_master("x\n", self.master)
        self.assertEqual(self.master_text(), before)
        self.assertEqual(os.listdir(self.dir), ["cookies.txt"])     # 暫存檔也刪了


class Flow(Fixture):
    def test_pass_replaces_reloads_and_recovers(self):
        with mock.patch.object(cookiewatch, "report_success") as rs, \
                self.assertLogs("musicbot", "INFO") as cm:
            code, body = cookieupload.start(cookie_file())
            self.assertEqual(code, 202)
            j = self.wait_job()
        self.assertTrue(j["ok"]); self.assertTrue(j["replaced"])
        self.assertIn(f"LOGIN_INFO\t{SECRET}-login", self.master_text())
        self.assertMode0600(stat.S_IMODE(os.stat(self.master).st_mode))
        rs.assert_called_once()
        # 測試用的是 0600 暫存複本，不是主檔；結束後暫存檔都刪掉
        path, mode, content = self.tested[0]
        self.assertNotEqual(os.path.abspath(path), os.path.abspath(self.master))
        self.assertMode0600(mode)
        self.assertIn("LOGIN_INFO", content)
        self.assertEqual(glob.glob(os.path.join(self.tmpdir, "musicbot-upload-*")), [])
        # 熱更新：yt-dlp 的執行時複本馬上是新內容
        rt = ytdl.cookie_opts().get("cookiefile")
        with open(rt, encoding="utf-8") as f:
            self.assertIn("LOGIN_INFO", f.read())
        # log 不含任何值
        self.assertNotIn(SECRET, "\n".join(cm.output))
        self.assertNotIn(SECRET, json.dumps(body) + json.dumps(cookieupload.status()))

    def test_bot_check_failure_keeps_master(self):
        before = self.master_text()
        self.resolve_err = Exception("ERROR: [youtube] x: Sign in to confirm you’re not a bot")
        with mock.patch.object(cookiewatch, "report_success") as rs:
            self.assertEqual(cookieupload.start(cookie_file())[0], 202)
            j = self.wait_job()
        self.assertFalse(j["ok"]); self.assertFalse(j["replaced"]); self.assertTrue(j["forceable"])
        self.assertIn("機器人驗證", j["message"])
        self.assertEqual(self.master_text(), before)
        rs.assert_not_called()
        self.assertEqual(glob.glob(os.path.join(self.tmpdir, "musicbot-upload-*")), [])

    def test_force_replaces_even_if_test_fails_but_no_recovery(self):
        self.resolve_err = RuntimeError("HTTP Error 500")
        with mock.patch.object(cookiewatch, "report_success") as rs:
            self.assertEqual(cookieupload.start(cookie_file(login=False), force=True)[0], 202)
            j = self.wait_job()
        self.assertTrue(j["replaced"]); self.assertFalse(j["ok"])
        self.assertIn("SID", self.master_text())
        rs.assert_not_called()

    def test_recovery_dm_after_failure_dm(self):
        sent = []
        cookiewatch._active[0] = True
        with mock.patch.object(cookiewatch, "send", lambda t: sent.append(t) or True):
            cookiewatch._mark_bad("bot_check", "播放 A")
            self.assertIn("網頁面板上傳", sent[0])                     # 失效私訊附上傳提示
            cookieupload.start(cookie_file())
            self.wait_job()
        self.assertEqual(len(sent), 2)
        self.assertIn("已恢復", sent[1])
        self.assertFalse(cookiewatch.is_bad())

    def test_invalid_does_not_start_job_or_touch_master(self):
        before = self.master_text()
        code, body = cookieupload.start(cookie_file(login=False))
        self.assertEqual(code, 400)
        self.assertEqual(body["code"], "no_login_info")
        self.assertTrue(body["forceable"])
        self.assertEqual(self.tested, [])
        self.assertEqual(self.master_text(), before)

    def test_not_configured(self):
        with mock.patch.dict(os.environ, {"YTDLP_COOKIES": ""}):
            code, body = cookieupload.start(cookie_file())
        self.assertEqual((code, body["code"]), (400, "not_configured"))

    def test_rate_limit_and_busy(self):
        for _ in range(cookieupload.RATE_MAX):
            self.assertEqual(cookieupload.start(cookie_file())[0], 202)
            self.wait_job()
        self.assertEqual(cookieupload.start(cookie_file())[0], 429)
        cookieupload._reset_for_tests()
        cookieupload._job["running"] = True
        self.assertEqual(cookieupload.start(cookie_file())[0], 409)
        cookieupload._job["running"] = False

    def test_status_has_no_values(self):
        st = cookieupload.status()
        self.assertTrue(st["exists"])
        self.assertFalse(st["login_info"])
        self.assertIn("health", st)
        self.assertNotIn(SECRET, json.dumps(st))
        self.assertNotIn(self.master, json.dumps(st))                  # 也不給路徑


class Reload(Fixture):
    def test_reload_picks_up_same_size_same_mtime(self):
        rt = ytdl.cookie_opts()["cookiefile"]
        st = os.stat(self.master)
        data = open(self.master, "rb").read().replace(b"-sid", b"-SID")      # 同大小
        with open(self.master, "wb") as f:
            f.write(data)
        os.utime(self.master, (st.st_atime, st.st_mtime))                # 同 mtime
        self.assertEqual(ytdl.cookie_opts()["cookiefile"], rt)
        self.assertNotIn(b"-SID", open(rt, "rb").read())                 # 沒 reload：還是舊的
        ytdl.reload_cookies()
        self.assertIn(b"-SID", open(ytdl.cookie_opts()["cookiefile"], "rb").read())


class Api(TW.Base):
    def setUp(self):
        super().setUp()
        self.fx = Fixture("setUp")
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)

    def up(self, raw=None, origin=None, force=False, c=None):
        import io
        data = {"file": (io.BytesIO(raw if raw is not None else cookie_file()), "cookies.txt")}
        if force:
            data["force"] = "1"
        return self.post("/api/cookies", c=c, origin=origin, data=data, content_type="multipart/form-data")

    def test_anonymous_401(self):
        self.assertEqual(self.get("/api/cookies").status_code, 401)
        self.assertEqual(self.up().status_code, 401)

    def test_friend_403(self):
        m, tok = self.friend()
        self.login(tok)
        self.assertEqual(self.get("/api/cookies").status_code, 403)
        before = self.fx.master_text()
        self.assertEqual(self.up().status_code, 403)
        self.assertEqual(self.fx.tested, [])
        self.assertEqual(self.fx.master_text(), before)
        page = self.get("/").get_data(as_text=True)
        self.assertNotIn('id="btnCookies"', page)
        self.assertNotIn('id="cookiesPop"', page)

    def test_owner_upload_file_and_paste(self):
        self.login(OWN_KEY)
        page = self.get("/").get_data(as_text=True)
        self.assertIn('id="btnCookies"', page)
        self.assertIn('id="cookiesPop"', page)
        r = self.up()
        self.assertEqual(r.status_code, 202, r.get_json())
        self.fx.wait_job()
        self.assertIn("LOGIN_INFO", self.fx.master_text())
        st = self.get("/api/cookies")
        self.assertEqual(st.status_code, 200)
        self.assertTrue(st.get_json()["login_info"])
        self.assertNotIn(SECRET, st.get_data(as_text=True))
        # 貼上文字（JSON）
        r = self.post("/api/cookies", json={"text": cookie_file().decode()})
        self.assertEqual(r.status_code, 202)
        self.fx.wait_job()

    def test_owner_validation_error_and_force(self):
        self.login(OWN_KEY)
        r = self.up(cookie_file(login=False))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["code"], "no_login_info")
        self.assertNotIn(SECRET, r.get_data(as_text=True))
        r = self.up(cookie_file(login=False), force=True)
        self.assertEqual(r.status_code, 202)
        self.fx.wait_job()

    def test_cross_site_blocked(self):
        self.login(OWN_KEY)
        before = self.fx.master_text()
        self.assertEqual(self.up(origin="https://evil.com").status_code, 403)
        self.assertEqual(self.fx.master_text(), before)

    def test_too_large_413(self):
        self.login(OWN_KEY)
        r = self.up(cookie_file() + b"#" * (cookieupload.MAX_BYTES + 100 * 1024))
        self.assertEqual(r.status_code, 413)

    def test_empty_400(self):
        self.login(OWN_KEY)
        self.assertEqual(self.post("/api/cookies", json={}).status_code, 400)
        self.assertEqual(self.post("/api/cookies", json={"text": 123}).status_code, 400)

    def test_owner_only_prefix(self):
        self.assertTrue(webauth.is_owner_only("/api/cookies"))


OWN_KEY = TW.OWN


class Static(unittest.TestCase):
    def test_js_never_reads_file_contents(self):
        js = open(os.path.join(ROOT, "static", "js", "app", "10-panels.js"), encoding="utf-8").read()
        part = js[js.index("function cookiesPanel"):js.index("function restoreBar")]
        self.assertNotIn("FileReader", part)
        self.assertNotIn(".text()", part)
        self.assertIn("'/api/cookies'", part)
        self.assertIn("cookiesPop: 'btnCookies'", js)


if __name__ == "__main__":
    unittest.main()
