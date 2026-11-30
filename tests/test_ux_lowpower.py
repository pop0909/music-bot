"""PR-UX-5：設定選單的「減少動畫與特效」三段切換、等化器尊重低效能、觸控 44px、CLS 防護。
契約測試只讀原始碼；行為測試用 Node 跑抽出來的低效能函式（沒 Node 自動略過）。
執行：python -m unittest tests.test_ux_lowpower
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from appjs import read_app_js  # noqa: E402
from test_ux_offline import NODE, ROOT, run_node, src  # noqa: E402


def lp_block(js):
    i = js.index("const LP_KEY = 'mb_lowpower';")
    return js[i:js.index("(function setupLowPower()", i)]


class LowPowerToggle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read_app_js()
        cls.html = src("templates", "index.html")

    def test_menu_row_present_and_stays_open(self):
        self.assertIn('id="btnLowPower"', self.html)
        row = re.search(r'<button[^>]+id="btnLowPower"[^>]*>', self.html).group(0)
        self.assertIn('role="menuitem"', row)
        self.assertIn('data-stay="1"', row)
        self.assertIn('id="lpState"', self.html)
        self.assertIn("if (it.dataset.stay) return;", self.js)

    def test_url_param_still_supported(self):
        self.assertIn("get('lowpower')", self.js)
        self.assertIn("localStorage.setItem(LP_KEY, q)", self.js)

    def test_fps_probe_only_in_auto(self):
        i = self.js.index("(function setupLowPower()")
        body = self.js[i:self.js.index("})();", i)]
        self.assertIn("lowPowerPref() !== 'auto'", body)

    def test_equalizer_respects_low_power(self):
        body = self.js[self.js.index("function updateEqualizer("):]
        body = body[:body.index("\n}\n")]
        self.assertIn("classList.contains('low-power')", body)
        self.assertIn("isPlaying === undefined", body)

    @unittest.skipUnless(NODE, "沒有 Node")
    def test_cycle_behaviour(self):
        code = r"""
const store = {}; const cls = new Set(); const els = {lpState:{textContent:''}, btnLowPower:{attrs:{}, setAttribute(k,v){this.attrs[k]=v;}}};
global.localStorage = { getItem:k=>k in store?store[k]:null, setItem:(k,v)=>{store[k]=String(v);}, removeItem:k=>{delete store[k];} };
global.document = { documentElement:{ classList:{ toggle:(c,on)=>{on?cls.add(c):cls.delete(c);}, contains:c=>cls.has(c) } },
                    getElementById:id=>els[id]||null };
let eq = 0; global.updateEqualizer = () => { eq++; };
const toasts = []; global.showToast = (m) => toasts.push(m);
""" + lp_block(self.js) + r"""
const out = [];
out.push([lowPowerPref(), applyLowPower(), els.lpState.textContent]);
_lpAuto = true; out.push([applyLowPower(), els.lpState.textContent]);
_lpAuto = false;
for (let i = 0; i < 3; i++) { const n = cycleLowPower(); out.push([n, store.mb_lowpower === undefined ? null : store.mb_lowpower, cls.has('low-power'), els.lpState.textContent]); }
console.log(JSON.stringify({out, eq, toasts, label: els.btnLowPower.attrs['aria-label']}));
"""
        r = run_node(code)
        self.assertEqual(r["out"][0], ["auto", False, "自動（目前關）"])
        self.assertEqual(r["out"][1], [True, "自動（目前開）"])
        self.assertEqual(r["out"][2], ["on", "1", True, "開"])
        self.assertEqual(r["out"][3], ["off", "0", False, "關"])
        self.assertEqual(r["out"][4], ["auto", None, False, "自動（目前關）"])
        self.assertGreaterEqual(r["eq"], 5)
        self.assertEqual(len(r["toasts"]), 3)
        self.assertIn("減少動畫與特效：", r["label"])


class TouchAndCls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = src("static", "css", "style.css")

    def coarse(self):
        i = self.css.index("@media (pointer: coarse) {")
        return self.css[i:self.css.index("\n}\n", i)]

    def test_touch_targets(self):
        c = self.coarse()
        for sel in (".btn-search::before { inset: -4px; }", ".search-src-btn { position: relative; min-width: 44px; }", ".search-src-btn::before", ".hdr-btn { width: 40px; height: 40px; }",
                    ".set-item { min-height: 44px; }"):
            self.assertIn(sel, c)

    def test_icon_font_swap_and_preload(self):
        icons = src("static", "css", "icons.css")
        self.assertNotIn("font-display:block", icons)
        self.assertIn("font-display:swap", icons)
        self.assertIn("font-display:swap", src("tools", "build_icons.py"))
        url = re.search(r"url\((/static/fonts/fa-solid-900\.woff2\?v=\w+)\)", icons).group(1)
        html = src("templates", "index.html")
        tag = re.search(r'<link rel="preload"[^>]+fa-solid-900[^>]+>', html).group(0)
        self.assertIn(f'href="{url}"', tag)         # 跟 icons.css 同一個網址，否則會下載兩次
        self.assertIn('as="font"', tag)
        self.assertIn("crossorigin", tag)

    def test_layout_reservations(self):
        self.assertRegex(self.css, r"\.app-header \{\n    position: sticky; top: 0; z-index: 40;\n    min-height: 68px;")
        self.assertIn("min-height: 52px", self.css[self.css.index(".skel-row {"):][:200])
        self.assertIn("@media (max-width: 640px), (hover: none) { .skel-row { min-height: 56px; } }", self.css)


if __name__ == "__main__":
    unittest.main()
