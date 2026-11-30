"""PR-UX-2：手機版面（P0-5 播放模式選單重疊 / 裁切、P0-6 極窄螢幕搜尋框只剩 68px）。
實際量測（320 / 390 / 1440 × 深淺色）在 tools/shot_ux_pr.py pr2；這裡鎖住修法不被改回去。
執行：python -m unittest tests.test_ux_mobile
"""
import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def src(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


class ModeMenu(unittest.TestCase):
    def setUp(self):
        self.css = src("static", "css", "style.css")
        self.html = src("templates", "index.html")

    def test_items_not_squashed(self):
        # 選單有 max-height 時 flex 子項預設會被壓扁 → 說明疊到下一項；一定要 flex: none
        self.assertIn(".mode-menu > * { flex: none; }", self.css)
        self.assertRegex(self.css, r"\.mode-menu \{ padding-bottom: \d+px; scroll-padding-block:")

    def test_loop_desc_short(self):
        menu = self.html[self.html.index('id="modeMenu"'):self.html.index('id="audioPlayer"')]
        descs = re.findall(r'<span class="mm-desc">([^<]+)</span>', menu)
        self.assertEqual(len(descs), 5)
        self.assertLessEqual(len(descs[0]), 20, descs[0])   # 循環說明在 320 寬最多兩行


class NarrowSearch(unittest.TestCase):
    def setUp(self):
        self.css = src("static", "css", "style.css")
        self.html = src("templates", "index.html")
        self.lists = src("static", "js", "app", "05-lists.js")

    def test_short_source_labels_keep_accessible_name(self):
        for full, short in (("YouTube", "YT"), ("Bilibili", "B站")):
            # PR-UX-6：可見的短字也要在名稱裡（WCAG 2.5.3 label-in-name）
            self.assertIn(f'aria-label="{full}（{short}）"><span class="src-long">{full}</span><span class="src-short" aria-hidden="true">{short}</span>', self.html)
        i = self.css.index("@media (max-width: 400px) {\n    .search-row { padding-left: 12px")
        block = self.css[i:self.css.index("\n}\n", i)]
        self.assertIn(".search-src-btn .src-long { display: none; }", block)
        self.assertIn(".search-icon { display: none; }", block)
        self.assertNotIn("font-size: 10px", block)   # 不靠縮字硬塞
        self.assertNotIn("font-size: .625rem", block)

    def test_short_placeholder_same_breakpoint(self):
        self.assertIn("window.matchMedia('(max-width: 400px)')", self.lists)
        self.assertIn("SEARCH_PLACEHOLDER_SHORT", self.lists)
        for v in re.findall(r"SEARCH_PLACEHOLDER_SHORT = \{ youtube: '([^']+)', bilibili: '([^']+)' \}", self.lists)[0]:
            self.assertLessEqual(len(v), 10, v)


if __name__ == "__main__":
    unittest.main()
