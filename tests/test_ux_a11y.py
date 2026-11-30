"""PR-UX-3：面板無障礙（P1-1 搜尋結果鍵盤、P1-2 編輯窗 dialog + 鎖焦點、P1-3 toast 朗讀 / 收合畫面 inert / h1、
P1-4 每列一個 Tab 停點、P1-5 淺色徽章對比、P1-6 下拉可讀名稱含可見文字）。
執行：python -m unittest discover -s tests -p "test_ux_a11y.py"
"""
import os
import re
import unittest

from appjs import read_app_js

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def src(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


def contrast(a, b):
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


class A11y(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read_app_js()
        cls.html = src("templates", "index.html")
        cls.css = src("static", "css", "style.css")

    def test_search_results_keyboard(self):
        self.assertIn("div.tabIndex = 0;", self.js)
        self.assertIn("div.setAttribute('role', 'button');", self.js)
        self.assertIn("if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); div.click(); }", self.js)
        self.assertIn("announce(`找到 ${data.results.length} 筆結果", self.js)
        self.assertIn('id="srStatus" role="status"', self.html)

    def test_edit_modal_dialog(self):
        m = self.html[self.html.index('id="editModal"'):self.html.index('id="askModal"')]
        self.assertIn('role="dialog" aria-modal="true" aria-labelledby="modalTitle"', m)
        self.assertIn('<label for="editUrl">歌曲網址</label>', m)
        self.assertIn('<label for="editTitle">', m)
        self.assertIn("function trapFocus(container, e)", self.js)
        self.assertIn("back.focus({ preventScroll: true })", self.js[self.js.index("function closeEditModal()"):])

    def test_toast_live_and_npview_inert_and_h1(self):
        self.assertIn("c.setAttribute('role', 'status'); c.setAttribute('aria-live', 'polite');", self.js)
        self.assertIn('id="npView" aria-hidden="true" inert', self.html)
        self.assertIn("npView.inert = !open;", self.js)
        self.assertEqual(len(re.findall(r"<h1\b", self.html)), 1)
        self.assertIn('<h1 class="sr-only">', self.html)
        self.assertIn('<h2 class="song-title" id="songTitle">', self.html)

    def test_roving_rows(self):
        lists = src("static", "js", "app", "05-lists.js")
        self.assertIn('class="drag-handle" tabindex="-1"', lists)
        self.assertIn('data-action="remove" tabindex="-1"', lists)
        self.assertIn('data-action="edit" tabindex="-1"', lists)
        self.assertIn('data-action="delete" tabindex="-1"', lists)
        self.assertNotIn('data-action="play" tabindex="-1"', lists)   # 第一顆留在 Tab 順序
        self.assertIn("t.matches('.list-item .item-btn, .list-item .drag-handle')", lists)
        ml = src("static", "js", "app", "11-mylist.js")
        for b in re.findall(r'<button class="item-btn[^>]*>', ml[ml.index("function row(pl)"):ml.index('<div class="ml-menu">')]):
            self.assertIn("aria-label=", b)

    def test_light_badge_contrast(self):
        m = re.search(r':where\(html\[data-theme="light"\]\) \.queue-badge-pos \{ color: (#[0-9a-f]{6}); \}', self.css)
        self.assertTrue(m)
        self.assertGreaterEqual(contrast(m.group(1), "#f9d9e9"), 4.5)

    def test_dropdown_name_contains_visible_text(self):
        self.assertIn("const nm = p ? `${kindName}：${shortName(p.name)}` : ph;", self.js)
        self.assertIn("list.setAttribute('aria-label', kindName);", self.js)
        self.assertNotIn("btn.setAttribute('aria-label', sel.getAttribute('aria-label') ||", self.js)


if __name__ == "__main__":
    unittest.main()
