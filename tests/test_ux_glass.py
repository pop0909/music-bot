"""PR-UX-7：假玻璃為主，真模糊（backdrop-filter）只在對話框，且低效能 / 減少動態 / 觸控時關閉。
實際外觀與 4× CPU 節流量測：python tools/shot_ux_pr.py pr7 <輸出>（UXSHOT_HEADED=1 量合成成本）
執行：python -m unittest tests.test_ux_glass
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_ux_offline import src  # noqa: E402


def rules_with(css, needle):
    """回傳含 needle 宣告的規則選擇器（粗略：往前找到最近的 {）"""
    out = []
    for m in re.finditer(needle, css):
        o = css.rfind("{", 0, m.start())
        sel = css[max(css.rfind("}", 0, o), css.rfind("*/", 0, o)) + 1:o].strip().split("\n")[-1].strip()
        decl = css[m.start():css.index(";", m.start())]
        out.append((sel, decl))
    return out


class GlassPolicy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = src("static", "css", "style.css")

    def test_real_blur_only_on_modal(self):
        live = [(s, d) for s, d in rules_with(self.css, r"(?<![-\w(])backdrop-filter\s*:") if "none" not in d]
        self.assertEqual([s for s, _ in live], ["html:not(.low-power) .modal"], live)
        for _, d in live:
            px = int(re.search(r"blur\((\d+)px\)", d).group(1))
            self.assertTrue(8 <= px <= 12, d)

    def test_blur_gated(self):
        i = self.css.index("html:not(.low-power) .modal {")
        head = self.css[self.css.rfind("@supports", 0, i):i]
        self.assertIn("(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)", head)
        self.assertIn("backdrop-filter: blur(1px)", head)

    def test_low_power_turns_blur_off(self):
        i = self.css.index("/* ================== 低效能模式")
        block = self.css[i:i + 600]
        self.assertIn("html.low-power .modal,", block)
        self.assertIn("backdrop-filter: none", block)

    def test_player_bar_is_fake_glass(self):
        self.assertIn(".player-bar { box-shadow: inset 0 1px 0 var(--glass-hi), var(--bar-shadow); }", self.css)
        self.assertNotRegex(self.css, r"\.player-bar\s*\{[^}]*backdrop-filter:\s*blur")
        self.assertIn(".glass { box-shadow: inset 0 1px 0 var(--glass-hi), var(--shadow); }", self.css)
        # 兩個主題都有定義
        for theme in (":root {", 'html[data-theme="light"] {'):
            j = self.css.rindex(theme)
            self.assertIn("--glass-hi", self.css[j:j + 300], theme)


if __name__ == "__main__":
    unittest.main()
