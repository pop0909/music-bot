"""PR-UX-4：Chrome 擴充功能 E1–E8。行為測試在 chrome-extension/test_popup.js、test_content.js（Node；沒有就略過）。
執行：python -m unittest discover -s tests -p "test_ux_extension.py"
"""
import json
import os
import shutil
import subprocess
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXT = os.path.join(ROOT, "chrome-extension")


def src(name):
    with open(os.path.join(EXT, name), encoding="utf-8") as f:
        return f.read()


class Extension(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "需要 node")
    def test_popup_behaviour(self):
        r = subprocess.run(["node", os.path.join(EXT, "test_popup.js")], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("popup.js OK", r.stdout)

    def test_e1_backoff_and_no_setinterval(self):
        p = src("popup.js")
        self.assertNotIn("setInterval(refresh", p)
        self.assertIn("POLL_BACKOFF_MS = [1000, 2000, 5000, 10000, 15000]", p)
        self.assertIn("if (noToken || document.hidden) return;", p)

    def test_e2_no_token(self):
        self.assertIn("code: 'no_token'", src("api.js"))
        o = src("options.js")
        self.assertIn("請在上面的欄位貼上金鑰", o)
        self.assertLess(o.index("if (!v)"), o.index("botApi("))   # 空金鑰不送測試

    def test_e3_popup_a11y(self):
        h = src("popup.html")
        self.assertIn("<title>音樂機器人</title>", h)
        self.assertIn('aria-label="音量"', h)
        self.assertIn('alt="封面"', h)
        self.assertIn("button.icon { flex: 0 0 44px; height: 44px;", h)
        self.assertIn("<main>", h)

    def test_e4_import_in_background(self):
        bg = src("background.js")
        self.assertIn("msg.type === 'importBg'", bg)
        self.assertIn("startImportPoll(msg.tabId, res.job)", bg)
        self.assertIn("_polling.has(jobId)", bg)
        p = src("popup.js")
        self.assertNotIn("for (let i = 0; i < 90; i++)", p)

    def test_e5_e8_content(self):
        c = src("content.js")
        self.assertIn("if (e.key !== 'Escape') return;", c)
        self.assertIn("if (document.hidden) { if (mo.disconnect) mo.disconnect(); }", c)

    def test_e6_options_form(self):
        h = src("options.html")
        self.assertIn('<form id="form">', h)
        self.assertIn('<button id="save" type="submit">', h)
        self.assertIn("addEventListener('submit'", src("options.js"))

    def test_e7_real_shortcuts(self):
        self.assertIn("chrome.commands.getAll()", src("popup.js"))
        self.assertIn('id="keys"', src("popup.html"))

    def test_version_bumped(self):
        self.assertEqual(json.loads(src("manifest.json"))["version"], "1.4.0")


if __name__ == "__main__":
    unittest.main()
