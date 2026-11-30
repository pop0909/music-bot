// node test_popup.js：用假 DOM / 假 chrome 跑 popup.js（E1 失敗退避、沒金鑰不輪詢、E2 文案、E4 交給背景、E7 實際快捷鍵）
const assert = require('assert'); const vm = require('vm'); const fs = require('fs');
const api = fs.readFileSync(__dirname + '/api.js', 'utf8');
const src = fs.readFileSync(__dirname + '/popup.js', 'utf8');

async function run({ token = 'T', fetchMode = 'ok', tabUrl = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ', shortcuts = null } = {}) {
  const nodes = {};
  const node = (id) => nodes[id] || (nodes[id] = { id, textContent: '', className: '', disabled: true, style: {}, title: '', value: '0', focused: false,
    focus() { this.focused = true; }, addEventListener() {}, set src(v) { this._src = v; } });
  let now = 0; const timers = new Map(); let tid = 0;
  const flush = () => new Promise((z) => setImmediate(z));
  async function advance(ms) {
    const end = now + ms;
    for (;;) {
      const due = [...timers].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      timers.delete(due[0]); now = due[1].at; due[1].fn();
      for (let i = 0; i < 6; i++) await flush();
    }
    now = end;
  }
  const calls = []; const sent = []; const store = { extToken: token };
  const listeners = { storage: [] };
  const chrome = {
    storage: { local: { get: async (k) => ({ [k]: store[k] }), set: async (o) => Object.assign(store, o) }, onChanged: { addListener: (f) => listeners.storage.push(f) } },
    tabs: { query: async () => [{ id: 7, url: tabUrl, title: 'Song - YouTube' }] },
    runtime: { sendMessage: async (m) => { sent.push(m); if (m.type === 'importBg') return { status: 'accepted', job: 'abcdef0123' }; return { status: 'ok' }; }, openOptionsPage() {} },
    commands: shortcuts ? { getAll: async () => shortcuts } : undefined,
  };
  const ctx = {
    console, URL, chrome, Date: { now: () => 1e12 + now },
    setTimeout: (fn, ms) => { timers.set(++tid, { at: now + (ms || 0), fn }); return tid; },
    clearTimeout: (id) => timers.delete(id),
    fetch: async (u) => { calls.push(u); if (fetchMode === 'down') throw new TypeError('Failed to fetch');
      return { ok: true, status: 200, json: async () => ({ status: 'ok', connected: true, queue_length: 1, volume: 50 }) }; },
    document: { hidden: false, getElementById: node, addEventListener() {}, activeElement: null },
    window: { addEventListener() {} },
  };
  vm.runInNewContext(api + '\n' + src, ctx);
  for (let i = 0; i < 10; i++) await flush();
  return { nodes, calls, sent, advance, store, listeners, flush, ctx };
}

(async () => {
  // E1：成功每秒一次
  let p = await run();
  const c0 = p.calls.length; await p.advance(3000);
  assert.strictEqual(p.calls.length - c0, 3, '成功時每秒更新');
  // E1：失敗退避 1 → 2 → 5 → 10 → 15 → 15
  p = await run({ fetchMode: 'down' });
  const d0 = p.calls.length; await p.advance(30000);
  const n30 = p.calls.length - d0;
  assert.ok(n30 <= 5, '失敗 30 秒內最多打 5 次（原本 30 次）：' + n30);
  assert.ok(n30 >= 3, '失敗仍會重試：' + n30);
  // E2：沒金鑰 → 不輪詢、不打 API、加入鈕停用、焦點到「設定金鑰」、文案指向下方連結
  p = await run({ token: '' });
  await p.advance(10000);
  assert.strictEqual(p.calls.length, 0, '沒金鑰不要送請求');
  assert.ok(p.nodes.add.disabled && p.nodes.next.disabled, '沒金鑰時加入鈕停用');
  assert.ok(p.nodes.opt.focused, '焦點帶到設定金鑰');
  assert.ok(p.nodes.np.textContent.includes('按下方「設定金鑰」'), p.nodes.np.textContent);
  // 存好金鑰 → 自動恢復
  p.store.extToken = 'T'; p.listeners.storage.forEach((f) => f({ extToken: { newValue: 'T' } }, 'local'));
  for (let i = 0; i < 6; i++) await p.flush();
  await p.advance(2000);
  assert.ok(p.calls.length >= 2, '存好金鑰後恢復更新');
  // E4：清單交給背景
  p = await run({ tabUrl: 'https://www.youtube.com/playlist?list=PLx' });
  assert.strictEqual(p.nodes.addList.disabled, false);
  await p.ctx.addList();
  const bg = p.sent.find((m) => m.type === 'importBg');
  assert.ok(bg && bg.tabId === 7 && bg.url.includes('PLx'), '送給背景追進度');
  assert.ok(!p.sent.some((m) => m.type === 'importStatus'), 'popup 不自己輪詢匯入');
  assert.ok(p.nodes.msg.textContent.includes('可以關掉'), p.nodes.msg.textContent);
  // E7：顯示實際快捷鍵
  p = await run({ shortcuts: [{ name: 'add-current', shortcut: 'Ctrl+Shift+Y' }, { name: 'skip-song', shortcut: '' }] });
  assert.strictEqual(p.nodes.keys.textContent, 'Ctrl+Shift+Y 加入');
  p = await run({ shortcuts: [{ name: 'add-current', shortcut: '' }, { name: 'skip-song', shortcut: '' }] });
  assert.ok(p.nodes.keys.textContent.includes('未設定'));
  console.log('popup.js OK');
})().catch((e) => { console.error(e); process.exit(1); });
