"""純白 / 純黑主題：直接改現有淺色 / 深色（不是新增主題）；卡片用邊框區分；對比 AA。
實際畫面與 axe：python tools/shot_ux_pr.py pr8 <輸出>
執行：python -m unittest tests.test_ux_theme
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_ux_offline import src  # noqa: E402


def block(css, head):
    i = css.index(head)
    return css[i:css.index("}", i)]


def hex_rgb(h):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def lum(c):
    f = [(v / 255) / 12.92 if v / 255 <= .03928 else (((v / 255) + .055) / 1.055) ** 2.4 for v in c]
    return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]


def ratio(a, b):
    x, y = lum(a), lum(b)
    return (max(x, y) + .05) / (min(x, y) + .05)


class PureThemes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = src("static", "css", "style.css")
        cls.dark = block(cls.css, ":root {\n    /* 純黑主題")
        cls.light = block(cls.css, 'html[data-theme="light"] {\n    color-scheme: light;')

    def var(self, blk, name):
        return re.search(re.escape(name) + r":\s*(#[0-9a-fA-F]{6})", blk).group(1)

    def test_backgrounds(self):
        self.assertEqual(self.var(self.dark, "--bg"), "#000000")
        self.assertEqual(self.var(self.light, "--bg"), "#ffffff")
        self.assertEqual(self.var(self.light, "--bg-2"), "#ffffff")

    def test_still_two_themes_only(self):
        self.assertEqual(len(re.findall(r'html\[data-theme="light"\] \{\n    color-scheme', self.css)), 1)
        self.assertNotIn('data-theme="black"', self.css)
        self.assertNotIn('data-theme="white"', self.css)

    def test_text_contrast_aa(self):
        for blk, bg in ((self.dark, "#000000"), (self.light, "#ffffff")):
            for name in ("--text", "--sub", "--faint", "--accent"):
                r = ratio(hex_rgb(self.var(blk, name)), hex_rgb(bg))
                self.assertGreaterEqual(r, 4.5, f"{name} on {bg}: {r:.2f}")

    def test_cards_use_borders(self):
        a = float(re.search(r"--glass-border: rgba\(255, 255, 255, ([\d.]+)\)", self.dark).group(1))
        self.assertGreaterEqual(a, .12)
        a = float(re.search(r"--glass-border: rgba\(30, 24, 48, ([\d.]+)\)", self.light).group(1))
        self.assertGreaterEqual(a, .14)
        self.assertIn("--glass: #ffffff;", self.light)      # 白卡在白底：靠邊框 + 淡陰影，不加灰底

    def test_no_old_tinted_backgrounds(self):
        for old in ("#07060b", "#f7f6fb", "248,247,252", "rgba(11,11,18", "rgba(17,17,27", "rgba(5,5,10"):
            self.assertNotIn(old, self.css, old)

    def test_theme_color_meta(self):
        html = src("templates", "index.html")
        self.assertIn('<meta name="theme-color" content="#000000">', html)
        self.assertIn(".content = '#ffffff';", html)
        self.assertIn("meta.content = t === 'light' ? '#ffffff' : '#000000';", src("static", "js", "app", "10-panels.js"))
        for f in ("login.html", "members.html"):
            t = src("templates", f)
            self.assertIn("--bg:#000000;", t, f)
            self.assertIn("--bg:#ffffff;", t, f)


if __name__ == "__main__":
    unittest.main()
