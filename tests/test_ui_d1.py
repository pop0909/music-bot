"""PR-D1（設計稿移植：色票與對比）：保留粉紅＋青色，只補對比缺口。
- 對話框輸入框邊框用 --field-border（≥3:1），placeholder 用 --faint（≥4.5:1）
- 模式選單的說明 / 狀態字不算進按鈕名稱（axe label-content-name-mismatch）
- 成員頁停用列不再整列 opacity .5（文字 2.1–3.7:1）
數字由 tools 外的無頭瀏覽器實算，這裡只鎖住寫法不被改回去。"""
import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


class D1Contrast(unittest.TestCase):
    def test_brand_colors_unchanged(self):
        css = read("static", "css", "style.css")
        self.assertIn("--accent: #ff2e97;", css)
        self.assertIn("--accent-2: #00e5ff;", css)
        self.assertIn("--accent: #d6006f;", css)
        self.assertNotIn("data-lowpower", css)

    def test_form_input_field_border_and_placeholder(self):
        css = read("static", "css", "style.css")
        self.assertIn(".form-input { border-color: var(--field-border); }", css)
        self.assertIn(".form-input::placeholder { color: var(--faint); opacity: 1; }", css)
        self.assertIn('html[data-theme="light"] .form-input::placeholder { color: var(--sub); }', css)
        self.assertIn(".form-input:focus { border-color: var(--accent); }", css)

    def test_mode_menu_names_match_visible_label(self):
        html = read("templates", "index.html")
        menu = html[html.index('id="modeMenu"'):html.index('id="audioPlayer"')]
        for bid, did in (("btnLoop", "loopDesc"), ("btnShuffle", "shuffleDesc"), ("btnSleep", "sleepDesc")):
            m = re.search(r'<button[^>]*id="%s"[^>]*>(.*?)</button>' % bid, menu, re.S)
            tag, body = m.group(0), m.group(1)
            self.assertIn('aria-describedby="%s"' % did, tag)
            self.assertNotIn("aria-label=", tag.split(">")[0])
            self.assertIn('<span class="sr-only mm-sr">', body)
            self.assertIn('<span class="mm-text" aria-hidden="true">', body)
            self.assertIn('<span class="mm-desc" id="%s">' % did, body)
        self.assertIn('id="loopIndicator" aria-hidden="true"', menu)
        self.assertIn('id="sleepIndicator" aria-hidden="true"', menu)
        core = read("static", "js", "app", "01-core.js")
        self.assertIn("node.querySelector(':scope > .mm-sr')", core)

    def test_members_disabled_row_not_faded(self):
        html = read("templates", "members.html")
        self.assertNotIn(".off { opacity: .5; }", html)
        self.assertIn(".off td:not(.acts-cell) { color: var(--sub); }", html)
        self.assertEqual(html.count("--pill-off"), 3)


if __name__ == "__main__":
    unittest.main()
