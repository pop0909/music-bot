"""PR-D2（設計稿移植：面板版面微調）：只改 style.css 檔尾一段，不動 DOM / JS。
- 觸控：.btn-search / .hdr-btn / .cdd-btn / .sel / .tab-btn / .search-src-btn 外觀 44px；.item-btn 刻意維持 36px（熱區靠 ::before）
- ≤400px 收斂留白（320 寬搜尋框 ≥120px，無頭瀏覽器實測 123px）
- 搜尋框焦點外圈畫在 .search-row
- 不新增 backdrop-filter / filter / will-change / @keyframes；低效能沿用 html.low-power（不用 data-lowpower）"""
import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CSS = open(os.path.join(ROOT, "static", "css", "style.css"), encoding="utf-8").read()
_i = CSS.index("PR-D2 設計稿移植")
D2 = CSS[CSS.rindex("/*", 0, _i):]


class D2Layout(unittest.TestCase):
    def test_no_new_effects(self):
        body = re.sub(r"/\*.*?\*/", "", D2, flags=re.S)
        for bad in ("backdrop-filter", "filter:", "will-change", "@keyframes", "animation", "transition", "position: fixed", "data-lowpower"):
            self.assertNotIn(bad, body, bad)

    def test_touch_44_but_item_btn_stays_36(self):
        coarse = D2[D2.index("@media (pointer: coarse)"):D2.index("@media (max-width: 400px)")]
        for sel in (".btn-search { width: 44px; height: 44px; }", ".hdr-btn { width: 44px; height: 44px; }",
                    ".sel, .cdd-btn { height: 44px; }", ".search-src-btn { min-height: 44px; }",
                    ".tab-btn, #homeTabs .tab-btn, .np-side .tab-btn { min-height: 44px; }"):
            self.assertIn(sel, coarse)
        body = re.sub(r"/\*.*?\*/", "", coarse, flags=re.S)
        self.assertNotIn(".item-btn", body)
        # 原本的 ::before 熱區還在：36 外觀 → 44 點擊範圍
        self.assertIn(".item-btn { width: 36px; }", CSS)
        self.assertIn(".item-btn::before { inset: -6px -4px; }", CSS)

    def test_narrow_padding_and_search_focus(self):
        self.assertIn(".app-header { padding: 8px 10px; margin-bottom: 10px; }", D2)
        self.assertIn(".search-row { padding-left: 10px; }", D2)
        self.assertIn(".search-row:focus-within:has(.search-input:focus-visible) { outline: 2px solid var(--accent); outline-offset: 2px; }", D2)

    def test_low_power_still_kills_modal_blur(self):
        self.assertIn("html.low-power .modal,", CSS)
        self.assertIn("html:not(.low-power) .modal {", CSS)
        self.assertIn("animation-duration: .01ms !important", CSS)   # reduced-motion 維持 .01ms（transitionend 才會觸發）
        self.assertEqual(len(re.findall(r"backdrop-filter:\s*blur", CSS)), 4)   # 跟 770ff92 一樣（沒有新增）


if __name__ == "__main__":
    unittest.main()
