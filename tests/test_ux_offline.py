"""PR-UX-1：離線與連線處理（P0-2 背景分頁釋放 SSE、P0-3 雙提示 + 請求逾時、P0-4 離線提示與狀態面板過期標示）。
契約測試只讀原始碼；行為測試用 Node 跑抽出來的前端函式（box / CI 有 Node 就跑，Windows 沒 Node 自動略過，不是必備）。
執行：python -m unittest tests.test_ux_offline
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from appjs import read_app_js  # noqa: E402


def src(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


def func_body(js, sig):
    i = js.index(sig)
    return js[i:js.index("\n}\n", i) + 2]


NODE = shutil.which("node")


def run_node(code, timeout=20):
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    if r.returncode != 0:
        raise AssertionError("node 失敗：\n" + r.stdout + r.stderr)
    return json.loads(r.stdout.strip().splitlines()[-1])


class NoOptimisticSuccessToast(unittest.TestCase):
    """P0-3：成功提示等伺服器回應後才出；失敗只留一則（同 key 蓋掉）"""
    @classmethod
    def setUpClass(cls):
        cls.js = read_app_js()

    def test_controls_toast_after_response(self):
        for sig, ok in (("function skipSong()", "'⏭️ 已跳過'"), ("function stopPlayback()", "'⏹️ 已停止'")):
            body = func_body(self.js, sig)
            self.assertNotIn("showToast(" + ok, body, sig)
            self.assertIn("reportActionResult(r, { msg: " + ok, body, sig)
        body = func_body(self.js, "function togglePlay()")
        for m in ("已暫停", "已恢復播放", "開始播放"):
            self.assertNotIn(f"showToast('⏸ {m}'", body)
            self.assertNotIn(f"showToast('▶ {m}'", body)
        self.assertIn("reportActionResult(r, { msg: okMsg })", body)

    def test_loop_shuffle_toast_after_response(self):
        ctl = src("static", "js", "app", "06-controls.js")
        i = ctl.index("const data = await API.loop(nextMode);")
        self.assertGreater(ctl.index("showToast(msgs[nextMode]"), i)
        i = ctl.index("const r = await API.shuffle(newMode);")
        self.assertGreater(ctl.index("已啟用隨機循環"), i)

    def test_report_action_result_uses_keys(self):
        body = func_body(self.js, "function reportActionResult(r, ok)")
        self.assertIn("(r && r.network) ? 'net'", body)
        self.assertIn("{ key }", body)
        self.assertIn("r.status === 'pending'", body)   # 202「處理中」也走同一個 key

    def test_clear_queue_checks_result(self):
        body = func_body(self.js, "async function clearQueue()")
        self.assertLess(body.index("if (actionFailed(r))"), body.index("已清空佇列"))

    def test_volume_network_error_reported(self):
        body = func_body(self.js, "function flushVolume()")
        self.assertIn("r.network", body)
        self.assertIn("key: 'net'", body)


class FetchTimeout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read_app_js()

    def test_api_uses_timeout(self):
        body = func_body(self.js, "async function api(method, path, body = null)")
        self.assertIn("fetchWithTimeout(path, opts, apiTimeoutFor(method, path))", body)
        self.assertNotIn("await fetch(path", body)
        # 不比伺服器的 15 秒「處理中」先放棄
        self.assertIn("API_TIMEOUT_MS = 20000", self.js)
        self.assertIn("AbortController", self.js)

    def test_other_fetches_have_timeout(self):
        self.assertIn("fetchWithTimeout('/api/ext/lists'", self.js)
        self.assertIn("fetchWithTimeout('/api/cookies'", self.js)

    @unittest.skipUnless(NODE, "沒有 Node（Windows 開發機可略過）")
    def test_timeout_behaviour(self):
        core = src("static", "js", "app", "01-core.js")
        a = core.index("const apiFail = new Map();")
        b = core.index("function gid()")
        snippet = core[a:b].replace("API_TIMEOUT_MS = 20000", "API_TIMEOUT_MS = 80")
        code = """
globalThis.location = { pathname: '/', search: '' };
console.error = () => {};
let mode = 'hang';
globalThis.fetch = (url, opts) => new Promise((res, rej) => {
  if (mode === 'down') return rej(new TypeError('Failed to fetch'));
  if (mode === 'ok') return res({ status: 200, json: async () => ({ status: 'ok' }) });
  opts.signal.addEventListener('abort', () => { const e = new Error('aborted'); e.name = 'AbortError'; rej(e); });
});
""" + snippet + """
(async () => {
  const t0 = Date.now();
  const hang = await api('POST', '/api/skip', {});
  const took = Date.now() - t0;
  mode = 'down'; const down = await api('POST', '/api/skip', {});
  mode = 'ok'; const ok = await api('GET', '/api/status');
  console.log(JSON.stringify({ hang, took, down, ok, slow: apiTimeoutFor('POST', '/api/search'), def: apiTimeoutFor('POST', '/api/skip') }));
})();
"""
        r = run_node(code)
        self.assertEqual(r["hang"]["status"], "error")
        self.assertTrue(r["hang"]["network"])
        self.assertTrue(r["hang"]["timeout"])
        self.assertLess(r["took"], 2000)
        self.assertEqual(r["hang"]["message"], r["down"]["message"])   # 逾時與斷網同一句
        self.assertTrue(r["down"]["network"])
        self.assertFalse(r["down"]["timeout"])
        self.assertEqual(r["ok"], {"status": "ok"})
        self.assertEqual(r["slow"], 60000)
        self.assertEqual(r["def"], 80)


class SseHiddenRelease(unittest.TestCase):
    """P0-2：背景滿 60 秒關 SSE，回前景重連；60 秒內切回不斷"""
    @classmethod
    def setUpClass(cls):
        cls.live = src("static", "js", "app", "04-live.js")

    def test_contract(self):
        self.assertIn("const SSE_HIDDEN_RELEASE_MS = 60000;", self.live)
        self.assertIn("document.addEventListener('visibilitychange', sseOnVisibility);", self.live)
        body = func_body(self.live, "function connectProgressStream(guildId)")
        self.assertIn("if (_sseParked && document.hidden) return;", body)

    @unittest.skipUnless(NODE, "沒有 Node（Windows 開發機可略過）")
    def test_behaviour(self):
        a = self.live.index("let sseSource = null;")
        b = self.live.index("function updateGuildSelect()")
        snippet = self.live[a:b]
        code = """
let now = 0; const timers = new Map(); let tid = 0;
globalThis.setTimeout = (fn, ms) => { timers.set(++tid, { at: now + ms, fn }); return tid; };
globalThis.clearTimeout = (id) => timers.delete(id);
function advance(ms) { now += ms; for (const [id, t] of [...timers]) if (t.at <= now) { timers.delete(id); t.fn(); } }
const listeners = {};
globalThis.document = { hidden: false, addEventListener: (ev, fn) => { listeners[ev] = fn; } };
function setHidden(h) { document.hidden = h; listeners.visibilitychange(); }
const opened = []; let open = 0;
globalThis.EventSource = class { constructor(u) { this.u = u; opened.push(u); open++; this.closed = false; }
  close() { if (!this.closed) { this.closed = true; open--; } } addEventListener() {} };
globalThis.state = { guildId: '42' };
globalThis.console.warn = () => {};
function updateStatusDot() {} function goLogin() {} function applyLiveState() {} function setOffline() {}
""" + snippet + """
const out = {};
connectProgressStream('42'); out.start = open;
setHidden(true); advance(30000); setHidden(false); out.quickSwitch = open; out.quickOpened = opened.length;
setHidden(true); advance(59000); out.at59 = open; advance(1500); out.at60 = open;
connectProgressStream('42'); out.guildSwitchWhileParked = open;   // 背景裡切伺服器也不連
setHidden(false); out.back = open; out.reopened = opened.length;
console.log(JSON.stringify(out));
"""
        r = run_node(code)
        self.assertEqual(r["start"], 1)
        self.assertEqual(r["quickSwitch"], 1)
        self.assertEqual(r["quickOpened"], 1)     # 60 秒內切回：沒有斷線重連
        self.assertEqual(r["at59"], 1)
        self.assertEqual(r["at60"], 0)            # 滿 60 秒釋放名額
        self.assertEqual(r["guildSwitchWhileParked"], 0)
        self.assertEqual(r["back"], 1)            # 回前景重連
        self.assertEqual(r["reopened"], 2)


class OfflineIndicators(unittest.TestCase):
    """P0-4：離線提示列、進度凍結、狀態面板過期標示"""
    @classmethod
    def setUpClass(cls):
        cls.js = read_app_js()
        cls.html = src("templates", "index.html")
        cls.css = src("static", "css", "style.css")

    def test_offline_bar(self):
        self.assertIn('id="offlineBar" role="status" hidden', self.html)
        self.assertIn(".offline-bar {", self.css)
        self.assertIn("pointer-events: none", self.css[self.css.index(".offline-bar {"):])
        body = func_body(self.js, "function setOffline(off)")
        self.assertIn("classList.toggle('is-offline', off)", body)
        self.assertIn("state.posBase = curPos()", body)   # 先凍結進度
        self.assertIn("markStatusStale", body)

    def test_progress_frozen_offline(self):
        body = func_body(self.js, "function curPos()")
        self.assertIn("!state.sseOffline", body)
        self.assertIn("!state.sseOffline", func_body(self.js, "function updateEqualizer(isPlaying)"))

    def test_status_panel_stale(self):
        self.assertIn('id="statusStale" role="status" hidden', self.html)
        self.assertIn(".status-pop.is-stale .st-list dd", self.css)
        panels = src("static", "js", "app", "10-panels.js")
        self.assertIn("markStale(true);", panels)
        self.assertIn("window.markStatusStale =", panels)
        self.assertIn("最後一次成功取得的資料", panels)

    def test_no_inline_script_added(self):
        # CSP：script-src 只允許 self + nonce；新加的 HTML 不能有 inline 事件
        import re
        bar = self.html[self.html.index('id="offlineBar"') - 40:self.html.index('id="offlineBar"') + 300]
        stale = self.html[self.html.index('id="statusStale"') - 40:self.html.index('id="statusStale"') + 80]
        for frag in (bar, stale):
            self.assertIsNone(re.search(r"\son[a-z]+=", frag), frag)
            self.assertNotIn("style=", frag)


if __name__ == "__main__":
    unittest.main()
