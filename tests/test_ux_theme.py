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


class DarkGlow(unittest.TestCase):
    """純黑底 + 淡光暈（讓假玻璃看得出來）：底色仍是 #000，光暈是一層固定、靜態、便宜的偽元素，只在深色"""
    @classmethod
    def setUpClass(cls):
        cls.css = src("static", "css", "style.css")
        i = cls.css.index('html:not([data-theme="light"]) body::before {')
        cls.rule = cls.css[i:cls.css.index("}", i)]

    def test_base_stays_black(self):
        self.assertIn("--bg: #000000;", block(self.css, ":root {\n    /* 純黑主題"))

    def test_glow_layer_static_and_cheap(self):
        r = self.rule
        self.assertIn("position: fixed", r)
        self.assertIn("z-index: -1", r)
        self.assertIn("pointer-events: none", r)
        self.assertIn("transform: translateZ(0)", r)          # 自己一個合成層：捲動不重畫
        self.assertEqual(r.count("radial-gradient("), 2)
        for bad in ("animation", "transition", "backdrop-filter", "filter:", "background-attachment"):
            self.assertNotIn(bad, r)

    def test_glow_low_alpha_dark_only(self):
        a = re.search(r"--glow-a: rgba\(255, 46, 151, ([\d.]+)\)", self.css)
        b = re.search(r"--glow-b: rgba\(0, 229, 255, ([\d.]+)\)", self.css)
        self.assertLessEqual(float(a.group(1)), .15)
        self.assertLessEqual(float(b.group(1)), .12)
        self.assertNotIn('html[data-theme="light"] body::before', self.css)
        self.assertNotIn("html.low-power body::before", self.css)   # 靜態一層，低效能也保留（零成本）

    def test_faint_aa_over_brightest_glow_on_card(self):
        # 光暈最亮處（粉色中心，13% 疊在黑上）再疊卡片 4% 白：--faint 仍要 ≥ 4.5
        dark = block(self.css, ":root {\n    /* 純黑主題")
        faint = hex_rgb(re.search(r"--faint:\s*(#[0-9a-fA-F]{6})", dark).group(1))
        a = float(re.search(r"--glow-a: rgba\(255, 46, 151, ([\d.]+)\)", self.css).group(1))
        glow = [c * a for c in (255, 46, 151)]
        card = [c * .04 + g * .96 for c, g in zip((255, 255, 255), glow)]
        self.assertGreaterEqual(ratio(faint, card), 4.5)
