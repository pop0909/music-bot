const $ = (id) => document.getElementById(id);
let tabVideo = null;
let tabList = null;
let lastStatus = null;
let pollTimer = null;
// E1：成功每 1 秒更新；失敗退避 1 → 2 → 5 → 10 → 15 秒；沒有金鑰就完全不輪詢（等設定頁存好金鑰再開始）
const POLL_OK_MS = 1000, POLL_BACKOFF_MS = [1000, 2000, 5000, 10000, 15000];
let pollFails = 0, noToken = false;

function setMsg(text, cls) {
  $('msg').textContent = text || '';
  $('msg').className = cls || '';
}

function render(s) {
  lastStatus = s;
  noToken = !!(s && s.code === 'no_token');
  if (noToken) s = Object.assign({}, s, { message: '尚未設定金鑰：請按下方「設定金鑰」貼上擁有者給你的金鑰' });
  setAddEnabled(!noToken);
  if (!s || s.status === 'error') {
    $('np').textContent = (s && s.message) || '讀取失敗';
    $('np').className = 'np err';
    $('meta').textContent = '';
    $('art').style.display = 'none';
    $('toggle').disabled = $('skip').disabled = $('vol').disabled = true;
    return;
  }
  $('np').className = 'np' + (s.current_title ? '' : ' muted');
  $('np').textContent = s.current_title ? ((s.is_paused ? '⏸️ ' : '🎶 ') + s.current_title) : (s.connected ? '⏹️ 待機中' : (s.asleep ? '💤 休眠中' : '💤 不在語音頻道'));
  $('meta').textContent = `佇列 ${s.queue_length} 首` + (s.voice_channel ? ` · 🔊 ${s.voice_channel}` : '') + (s.guild_name ? ` · ${s.guild_name}` : '') + (s.you ? ` · 我是 ${s.you}` : '');
  const has = !!(s.thumbnail && s.current_title);
  $('art').style.display = has ? 'block' : 'none';
  if (has) $('art').src = s.thumbnail;
  const el = Number(s.elapsed) || 0, dur = Number(s.duration) || 0;
  $('elapsed').textContent = s.elapsed_str || '0:00';
  $('duration').textContent = dur ? (s.duration_str || '') : '';
  $('barFill').style.width = dur ? Math.min(100, (el / dur) * 100) + '%' : '0';
  const live = !!(s.connected && (s.is_playing || s.is_paused || s.current_title));
  $('toggle').disabled = !s.connected;
  $('skip').disabled = !live;
  $('vol').disabled = false;
  if (document.activeElement !== $('vol')) $('vol').value = String(s.volume != null ? s.volume : 100);
  $('toggle').textContent = s.is_paused || !s.is_playing ? '▶️' : '⏸️';
}

// 沒金鑰時「加入」類按鈕也不能按（原本只停用播放 / 跳過 / 音量）
function setAddEnabled(on) {
  $('add').disabled = $('next').disabled = !(on && tabVideo);
  $('addList').disabled = !(on && tabList);
}

async function refresh() {
  const s = await botApi('/api/ext/status');
  render(s);
  return s;
}

function schedulePoll() {
  clearTimeout(pollTimer);
  if (noToken || document.hidden) return;   // 沒金鑰 / popup 被藏起來：不打 API
  const wait = pollFails ? POLL_BACKOFF_MS[Math.min(pollFails, POLL_BACKOFF_MS.length) - 1] : POLL_OK_MS;
  pollTimer = setTimeout(async () => {
    const s = await refresh();
    pollFails = (!s || s.status === 'error') ? pollFails + 1 : 0;
    schedulePoll();
  }, wait);
}

// E7：顯示使用者實際設定的快捷鍵（可在 chrome://extensions/shortcuts 改掉 manifest 的建議組合）
async function showShortcuts() {
  if (!chrome.commands || !chrome.commands.getAll) return;
  try {
    const cmds = await chrome.commands.getAll();
    const key = (name) => { const c = cmds.find((x) => x.name === name); return c && c.shortcut ? c.shortcut : ''; };
    const a = key('add-current'), n = key('skip-song');
    $('keys').textContent = (a || n)
      ? [a && `${a} 加入`, n && `${n} 下一首`].filter(Boolean).join(' · ')
      : '快捷鍵未設定（chrome://extensions/shortcuts）';
  } catch (_) {}
}

async function add(next) {
  if (!tabVideo) return;
  $('add').disabled = $('next').disabled = true;
  const res = await chrome.runtime.sendMessage({ type: 'add', url: tabVideo.url, title: tabVideo.title, next });
  setMsg(res.message || (res.status === 'error' ? '失敗' : '已加入'), res.status === 'error' ? 'err' : 'ok');
  setAddEnabled(!noToken);
  refresh();
}

function importText(job) {
  const extra = job.full_skipped ? `（${job.full_skipped} 首佇列已滿沒加進去）` : '';
  if (job.status === 'done') return [`已加入 ${job.added || 0} 首${job.name ? '：「' + job.name + '」' : ''}${extra}`, 'ok'];
  if (job.status === 'error') return [job.message || '匯入失敗', 'err'];
  return [`正在讀取清單…${job.total ? `（${job.done || 0}/${job.total}）` : ''}（進度會顯示在分頁上）`, 'muted'];
}

// E4：整份清單交給背景（background.js 的 pollImport）追進度、在分頁上顯示提示；
// popup 關掉也不會中斷。popup 重開時只查一次最近那份的狀態。
async function addList() {
  if (!tabList) return;
  $('addList').disabled = true;
  setMsg('正在讀取清單…', 'muted');
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const res = await chrome.runtime.sendMessage({ type: 'importBg', url: tabList.url, tabId: tab ? tab.id : -1 });
  if (!res || res.status === 'error' || !res.job) {
    setMsg((res && res.message) || '匯入失敗', 'err');
    setAddEnabled(!noToken);
    return;
  }
  setMsg('已開始加入，進度會顯示在分頁上（可以關掉這個視窗）', 'ok');
  setAddEnabled(!noToken);
}

async function showLastImport() {
  const { lastImport } = await chrome.storage.local.get('lastImport');
  if (!lastImport || !lastImport.job || Date.now() - (lastImport.at || 0) > 10 * 60 * 1000) return;
  const s = await chrome.runtime.sendMessage({ type: 'importStatus', id: lastImport.job });
  if (!s || s.status === 'error' || !s.job) return;
  const [t, cls] = importText(s.job);
  setMsg('最近的清單：' + t, cls);
}

async function control(action, extra) {
  const body = Object.assign({ action }, extra || {});
  const res = await chrome.runtime.sendMessage({ type: 'control', body });
  if (res && res.status === 'error') setMsg(res.message || '操作失敗', 'err');
  await refresh();
}

(async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const v = tab && videoFrom(tab.url);
  const lst = tab && listFrom(tab.url);
  if (v) {
    tabVideo = { url: v.url, title: cleanTitle(tab.title || '') };
    $('add').disabled = $('next').disabled = false;
  } else if (lst) {
    tabList = lst;
    $('listRow').style.display = 'flex';
    $('addList').disabled = false;
    setMsg('這個分頁是播放清單，可以整份加入佇列', 'muted');
  } else {
    $('add').title = $('next').title = '目前分頁不是 YouTube 或 Bilibili 影片';
    setMsg('打開 YouTube 或 B 站影片頁面後就能加入', 'muted');
  }
  if (v && lst) {
    tabList = lst;
    $('listRow').style.display = 'flex';
  }
  $('add').onclick = () => add(false);
  $('next').onclick = () => add(true);
  $('addList').onclick = () => addList();
  $('toggle').onclick = () => control('toggle');
  $('skip').onclick = () => control('skip');
  $('vol').addEventListener('change', () => control('volume', { level: Number($('vol').value) }));
  $('opt').onclick = (e) => { e.preventDefault(); chrome.runtime.openOptionsPage(); };
  showShortcuts();
  const s = await refresh();
  if (noToken) $('opt').focus();   // E2：直接帶到「設定金鑰」
  else if (s && s.status === 'error') pollFails = 1;
  schedulePoll();
  showLastImport();
  // 設定頁存好金鑰 → popup 還開著就自動恢復更新
  if (chrome.storage.onChanged) chrome.storage.onChanged.addListener((ch, area) => {
    if (area === 'local' && ch.extToken) { pollFails = 0; noToken = false; refresh().then(schedulePoll); }
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) schedulePoll(); else clearTimeout(pollTimer); });
  window.addEventListener('pagehide', () => clearTimeout(pollTimer));
})();
