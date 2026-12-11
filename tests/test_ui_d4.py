"""PR-D4（設計稿移植：Chrome 擴充功能 popup）：配色改成面板同一組粉紅＋青色、跟系統偏好的淺色版、
文字連結 44px 熱區；body 維持 320 + 左右 12（總寬 344），不加權限、不加外部請求。"""
import json
import os
import re
import unittest

EXT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "chrome-extension")


def src(n):
    with open(os.path.join(EXT, n), encoding="utf-8") as f:
        return f.read()


class D4Popup(unittest.TestCase):
    def test_palette_and_light(self):
        h = src("popup.html")
        css = re.sub(r"/\*.*?\*/", "", h[h.index("<style>"):h.index("</style>")], flags=re.S)
        self.assertIn("@media (prefers-color-scheme: light)", css)
        self.assertIn("--accent:#ff2e97", css)
        self.assertIn("--accent:#d6006f", css)
        self.assertNotIn("#6c5ce7", css)
        self.assertIn("body { width: 320px; margin: 0; padding: 12px;", css)
        self.assertNotRegex(css, r"html\s*,\s*body|@keyframes|animation|transition|backdrop-filter|url\(")
        self.assertIn(".hint a { display: inline-flex; align-items: center; min-height: 44px;", css)

    def test_manifest_no_new_permissions(self):
        man = json.loads(src("manifest.json"))
        self.assertEqual(man["version"], "1.4.2")
        self.assertEqual(man["permissions"], ["storage", "contextMenus", "activeTab", "scripting"])
        self.assertIn("1.4.2", src("README.md"))


if __name__ == "__main__":
    unittest.main()
