"""PR-D3（設計稿移植：登入頁＋成員頁，只改兩頁內嵌樣式）：錯誤提示框、一次性金鑰卡片醒目（無動畫）、
手機 44px、成員表操作欄有表頭文字（axe empty-table-header）。保留粉紅＋青色。"""
import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


class D3Auth(unittest.TestCase):
    def test_login(self):
        h = read("templates", "login.html")
        self.assertIn("padding: 28px 26px;", h)
        self.assertIn(".err:not(:empty) { padding: 10px 12px; border: 1px solid", h)
        self.assertIn("min-height: 52px", h)            # Discord 按鈕
        self.assertIn("--accent:#ff2e97", h)
        self.assertNotRegex(h, r"@keyframes|animation:|backdrop-filter")

    def test_members(self):
        h = read("templates", "members.html")
        self.assertIn('<th><span class="sr-only">操作</span></th>', h)
        self.assertIn("#newtok { border: 2.5px solid var(--accent);", h)
        self.assertIn("min-height: 44px", h)
        self.assertIn("@media (pointer: coarse), (max-width: 760px)", h)
        for lab in ("名字", "狀態", "點歌", "Discord", "最後使用", "建立"):
            self.assertIn('data-label="%s"' % lab, h)
        css = re.sub(r"/\*.*?\*/", "", h[h.index("<style>"):h.index("</style>")], flags=re.S)
        self.assertNotRegex(css, r"@keyframes|animation|transition|backdrop-filter")


if __name__ == "__main__":
    unittest.main()
