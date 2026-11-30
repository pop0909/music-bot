const tok = document.getElementById('tok'), msg = document.getElementById('msg');
chrome.storage.local.get('extToken').then(({ extToken }) => { if (extToken) tok.value = extToken; else tok.focus(); });
// 包在 <form> 裡：在輸入框按 Enter 也會送出（跟按「儲存並測試」同一段）
document.getElementById('form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const v = tok.value.trim();
  if (!v) {   // 人已經在選項頁：不要叫他「去選項頁」，也不要送空金鑰的測試請求
    await chrome.storage.local.remove('extToken');
    msg.textContent = '請在上面的欄位貼上金鑰，再按「儲存並測試」'; msg.className = 'err';
    tok.focus();
    return;
  }
  await chrome.storage.local.set({ extToken: v });
  msg.textContent = '測試連線中…'; msg.className = '';
  const s = await botApi('/api/ext/status');
  if (s.status === 'error') { msg.textContent = '❌ ' + s.message; msg.className = 'err'; }
  else { msg.textContent = `✅ 已連線${s.guild_name ? '：' + s.guild_name : ''}（佇列 ${s.queue_length} 首）${s.you ? '，身分：' + s.you : ''}`; msg.className = 'ok'; }
});
