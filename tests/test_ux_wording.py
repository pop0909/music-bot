"""PR-UX-6：用詞統一（P2-1）與字級改 rem（P2-2）。
執行：python -m unittest tests.test_ux_wording
"""
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from appjs import read_app_js  # noqa: E402
from test_ux_offline import src  # noqa: E402

FONT_DECL = re.compile(r"(?<![-\w])(font-size|font)\s*:\s*([^;}\"]+)")


class Wording(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = src("templates", "index.html")
        cls.js = read_app_js()

    def test_np_kicker_follows_state(self):
        self.assertIn('<span id="npKicker">尚未播放</span>', self.html)
        self.assertIn("kick.textContent = title ? '正在播放' : '尚未播放';", self.js)

    def test_modes_menu_full_names(self):
        self.assertIn('<span class="ctrl-label">自動推薦</span>', self.html)
        self.assertIn('<span class="ctrl-label">音量平衡</span>', self.html)
        self.assertNotIn('<span class="ctrl-label">推薦</span>', self.html)
        self.assertNotIn('<span class="ctrl-label">平衡</span>', self.html)

    def test_song_url_label(self):
        self.assertIn('for="editUrl">歌曲網址', self.html)
        self.assertNotIn("YouTube 網址", self.html)

    def test_no_personal_list_wording_in_ui(self):
        for f in (("templates", "index.html"), ("templates", "members.html"), ("chrome-extension", "content.js"),
                  ("chrome-extension", "popup.html")):
            body = src(*f)
            # 程式註解可以留；畫面上的字（引號 / 標籤內）不再寫「個人歌單」
            self.assertIsNone(re.search(r"['\">][^'\"<>\n]*個人歌單", body), f)
        self.assertNotIn("'會建立一份新的個人歌單", self.js)

    def test_extension_play_next_wording(self):
        # 面板的「下一首」= 跳過；擴充功能的「排到下一首」= 加到佇列最前面，兩個動作不再撞名
        for f in ("popup.html", "background.js", "content.js", "README.md"):
            body = src("chrome-extension", f)
            self.assertNotIn("下一首播", body, f)
        self.assertIn(">排到下一首</button>", src("chrome-extension", "popup.html"))
        self.assertEqual(json.loads(src("chrome-extension", "manifest.json"))["version"], "1.4.1")

    def test_label_in_name_for_short_sources(self):
        # 不用 aria-label 蓋掉看得到的字（axe label-content-name-mismatch）
        for b in re.findall(r'<button[^>]+class="search-src-btn[^>]*>', self.html):
            self.assertNotIn("aria-label", b)
        self.assertIn('<span class="src-short">YT</span>', self.html)


class RemFontSizes(unittest.TestCase):
    def test_no_px_font_sizes(self):
        for f in (("static", "css", "style.css"), ("templates", "login.html"), ("templates", "members.html")):
            body = src(*f)
            bad = []
            for prop, val in FONT_DECL.findall(body):
                v = re.sub(r"max\(16px, 1rem\)", "", val)
                if re.search(r"\d(px)\b", v):
                    bad.append(f"{prop}: {val.strip()[:60]}")
            self.assertEqual(bad, [], f)

    def test_inputs_never_below_16px_on_ios(self):
        css = src("static", "css", "style.css")
        self.assertIn(".ask-modal .form-input { font-size: max(16px, 1rem);", css)
        self.assertIn("font-size: max(16px, 1rem)", src("templates", "login.html"))

    def test_scale_preserved_at_default_root(self):
        css = src("static", "css", "style.css")
        i = css.index("body {")
        self.assertIn("font-size: .875rem;", css[i:i + 120])   # 原本 14px


if __name__ == "__main__":
    unittest.main()
