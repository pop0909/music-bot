"""PR-UX 改前 / 改後截圖 + 行為檢查（本機 sim.py；所有外網含 discord.com / YouTube / ytimg 一律攔掉）。
用法：python tools/shot_ux_pr.py <pr1|pr2|pr3|pr5|pr6|pr7|pr8|pr9> <輸出資料夾> [專案根目錄（預設本檔所在的專案；拍「改前」時指向舊版工作樹）]
深色 / 淺色 × 1440 / 390（pr2 再加 320）。結果寫進 <輸出資料夾>/report.json；有問題結束碼 1。"""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.async_api import async_playwright

PR = sys.argv[1]
OUT = sys.argv[2]
ROOT = os.path.abspath(sys.argv[3] if len(sys.argv) > 3 else os.path.join(os.path.dirname(__file__), ".."))
OWNER = "OWNER-TOKEN-TEST"
os.makedirs(OUT, exist_ok=True)
BLOCKED = {}
REPORT = {"root": ROOT, "pr": PR, "checks": {}, "problems": []}
SONG = "https://www.youtube.com/watch?v=AAAAAAAAAAA"

# 記錄 EventSource（看背景分頁有沒有釋放 SSE）
ES_PROBE = """(() => { const O = window.EventSource; if (!O) return; window.__es = [];
  window.EventSource = function (u, o) { const s = new O(u, o); window.__es.push(s); return s; };
  window.EventSource.prototype = O.prototype; Object.assign(window.EventSource, { CONNECTING: 0, OPEN: 1, CLOSED: 2 }); })();"""


def start_sim():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    data = tempfile.mkdtemp(prefix="v6sim-uxpr-")
    env = dict(os.environ, SIM_PORT=str(port), SIM_SONG_LEN="240", SIM_DATA=data, PYTHONIOENCODING="utf-8", DISCORD_TOKEN="x")
    env.pop("YTDLP_COOKIES", None)
    log = open(os.path.join(data, "sim.log"), "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "tools", "sim.py")], cwd=ROOT, env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(200):
        if proc.poll() is not None:
            raise RuntimeError(f"模擬器啟動失敗（看 {log.name}）")
        try:
            urllib.request.urlopen(urllib.request.Request(base + "/login", headers={"Host": "localhost"}), timeout=2)
            return proc, base
        except Exception:
            time.sleep(0.25)
    proc.kill()
    raise RuntimeError("模擬器沒有回應")


def problem(msg):
    print("!!", msg, flush=True)
    REPORT["problems"].append(msg)


async def toasts(pg):
    return await pg.eval_on_selector_all(".toast-container .toast", "els => els.filter(e => !e._leaving && getComputedStyle(e).opacity !== '0').map(e => e.textContent.trim())")


async def open_page(br, base, theme, w, h, bypass_csp=False):
    ctx = await br.new_context(viewport={"width": w, "height": h}, color_scheme=theme, locale="zh-TW", bypass_csp=bypass_csp,
                               is_mobile=w < 600, has_touch=w < 600, device_scale_factor=2 if w < 600 else 1)
    cut = {"on": False}

    async def guard(route):
        u = route.request.url
        if u.startswith(base):
            if cut["on"]:
                return await route.abort("internetdisconnected")
            return await route.continue_()
        host = u.split("/")[2] if "://" in u else u[:40]
        BLOCKED[host] = BLOCKED.get(host, 0) + 1
        if route.request.resource_type == "image":
            return await route.fulfill(status=404, body="")
        return await route.abort()

    await ctx.route("**/*", guard)
    pg = await ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append("pageerror " + str(e)))
    await pg.add_init_script(f"try{{localStorage.setItem('theme','{theme}')}}catch(e){{}};" + ES_PROBE)
    await pg.goto(base + "/login", wait_until="domcontentloaded")
    await pg.fill("#key", OWNER)
    await pg.click("button[type=submit]")
    await pg.wait_for_function("() => !location.pathname.includes('/login')", timeout=10000)
    await pg.wait_for_timeout(1500)
    return ctx, pg, cut, errs


async def pick_guild(pg):
    if not await pg.evaluate("() => document.getElementById('guildSelect').value"):
        await pg.click(".sel-wrap.cdd:has(#guildSelect) .cdd-btn"); await pg.wait_for_timeout(200)
        await pg.keyboard.press("Enter"); await pg.wait_for_timeout(1500)
    if not await pg.evaluate("async () => (await (await fetch('/api/status?guild_id=' + state.guildId)).json()).is_connected"):
        await pg.evaluate("() => API.joinVoice('999')"); await pg.wait_for_timeout(1500)


async def ensure_playing(pg):
    await pick_guild(pg)
    await pg.evaluate(f"async () => {{ if (!state.currentTitle) await API.queueAdd('{SONG}', '測試歌 A'); }}")
    await pg.evaluate("async () => { await API.queueAdd('https://www.youtube.com/watch?v=BBBBBBBBBBB', '測試歌 B'); await API.queueAdd('https://www.youtube.com/watch?v=CCCCCCCCCCC', '測試歌 C'); }")
    try:
        await pg.wait_for_function("() => state.isPlaying && state.currentTitle", timeout=15000)
    except Exception:
        problem("模擬器沒開始播放")
    await pg.wait_for_timeout(1200)
    # 清掉剛剛的「已加入」提示
    await pg.evaluate("() => document.querySelectorAll('.toast-container .toast').forEach(t => t.remove())")


async def shot(pg, name):
    p = os.path.join(OUT, name + ".png")
    await pg.screenshot(path=p)
    print("wrote", p, flush=True)


async def go_offline(pg, ctx, cut):
    """斷線：之後的請求一律失敗；正在連的 SSE 也關掉讓它重連（重連會失敗）"""
    cut["on"] = True
    await ctx.set_offline(True)
    # 已建立的串流不受路由影響：模擬連續 3 次中斷 → 前端關掉並退避重連（重連會被上面擋掉）
    for _ in range(3):
        await pg.evaluate("() => (window.__es || []).forEach(s => { if (s.readyState !== 2 && s.onerror) s.onerror(new Event('error')); })")
    try:
        await pg.wait_for_function("() => document.getElementById('statusText').textContent.includes('離線')", timeout=25000)
    except Exception:
        problem("斷線後頂欄沒變成「離線」")


async def go_online(pg, ctx, cut):
    cut["on"] = False
    await ctx.set_offline(False)


async def scene_pr1(br, base, theme, w, h):
    tag = f"{theme}_{w}"
    ctx, pg, cut, errs = await open_page(br, base, theme, w, h)
    await ensure_playing(pg)
    await shot(pg, f"{tag}_01_playing")
    await go_offline(pg, ctx, cut)
    await pg.wait_for_timeout(800)
    t0 = await pg.evaluate("() => document.getElementById('currentTime').textContent")
    await pg.wait_for_timeout(2200)
    t1 = await pg.evaluate("() => document.getElementById('currentTime').textContent")
    REPORT["checks"][f"{tag}_progress_frozen_offline"] = t0 == t1
    await shot(pg, f"{tag}_02_offline")
    # 離線按「下一首」→ 只能有一則（錯誤）提示
    await pg.evaluate("() => document.querySelectorAll('.toast-container .toast').forEach(t => t.remove())")
    await pg.click("#btnSkip")
    await pg.wait_for_timeout(1200)
    ts = await toasts(pg)
    REPORT["checks"][f"{tag}_offline_skip_toasts"] = ts
    await shot(pg, f"{tag}_03_offline_click_next")
    # 再按播放 / 暫停：仍只有一則
    await pg.click("#btnPlay")
    await pg.wait_for_timeout(1200)
    ts2 = await toasts(pg)
    REPORT["checks"][f"{tag}_offline_skip_then_play_toasts"] = ts2
    # 狀態面板
    await pg.click("#btnSettings")
    await pg.wait_for_timeout(300)
    await pg.click("#btnStatus")
    await pg.wait_for_selector("#statusPop:not([hidden])")
    await pg.wait_for_timeout(1500)
    st = await pg.evaluate("() => ({ stale: document.getElementById('statusPop').classList.contains('is-stale'), note: (document.getElementById('statusStale') || {}).textContent || null, ready: document.querySelector('#statusPop [data-k=ready]').textContent })")
    REPORT["checks"][f"{tag}_status_offline"] = st
    await shot(pg, f"{tag}_04_offline_status_panel")
    await pg.keyboard.press("Escape"); await pg.keyboard.press("Escape")
    # 恢復
    await go_online(pg, ctx, cut)
    try:
        await pg.wait_for_function("() => !document.getElementById('statusText').textContent.includes('離線')", timeout=40000)
        REPORT["checks"][f"{tag}_recovered"] = True
    except Exception:
        REPORT["checks"][f"{tag}_recovered"] = False
    await pg.wait_for_timeout(800)
    bar = await pg.evaluate("() => { const b = document.getElementById('offlineBar'); return b ? b.hidden : null; }")
    REPORT["checks"][f"{tag}_offline_bar_hidden_after_recover"] = bar
    await shot(pg, f"{tag}_05_back_online")
    if errs:
        problem(f"{tag} 頁面錯誤：{errs[:3]}")
    await ctx.close()


MENU_PROBE = """() => { const m = document.getElementById('modeMenu'); const items = [...m.children].filter(e => !e.classList.contains('mm-sep'));
  const out = { overlaps: [], squashed: [], menuH: m.clientHeight, scrollH: m.scrollHeight };
  for (let i = 0; i < items.length; i++) { const r = items[i].getBoundingClientRect();
    if (items[i].scrollHeight > items[i].clientHeight + 1) out.squashed.push(i);
    if (i + 1 < items.length && r.bottom > items[i + 1].getBoundingClientRect().top + 0.5) out.overlaps.push(i); }
  m.scrollTop = m.scrollHeight; const mr = m.getBoundingClientRect();
  const last = items[items.length - 1].querySelector('.mm-desc').getBoundingClientRect();
  out.lastDescVisible = last.bottom <= mr.bottom + 0.5 && last.top >= mr.top; m.scrollTop = 0;
  out.inViewport = mr.top >= 0 && mr.bottom <= innerHeight && mr.left >= 0 && mr.right <= innerWidth;
  return out; }"""

SEARCH_PROBE = """() => { const i = document.getElementById('searchInput'); const r = document.querySelector('.search-row').getBoundingClientRect();
  return { inputW: i.clientWidth, placeholder: i.placeholder, rowRight: r.right, vw: innerWidth,
    srcNames: [...document.querySelectorAll('.search-src-btn')].map(b => b.getAttribute('aria-label') || b.innerText.trim()) }; }"""


async def scene_pr2(br, base, theme, w, h):
    tag = f"{theme}_{w}"
    ctx, pg, cut, errs = await open_page(br, base, theme, w, h)
    await ensure_playing(pg)
    REPORT["checks"][f"{tag}_search"] = await pg.evaluate(SEARCH_PROBE)
    await shot(pg, f"{tag}_01_home_search")
    # 模式選單：手機在展開畫面裡，桌面在播放列
    if w < 1180 and not await pg.evaluate("() => npOpen"):
        await pg.evaluate("() => openNpView()"); await pg.wait_for_timeout(700)
    await pg.click("#btnModes"); await pg.wait_for_timeout(400)
    REPORT["checks"][f"{tag}_modes_menu"] = await pg.evaluate(MENU_PROBE)
    await shot(pg, f"{tag}_02_modes_menu")
    await pg.evaluate("() => { const m = document.getElementById('modeMenu'); m.scrollTop = m.scrollHeight; }")
    await pg.wait_for_timeout(150)
    await shot(pg, f"{tag}_03_modes_menu_scrolled")
    await pg.keyboard.press("Escape")
    if errs:
        problem(f"{tag} 頁面錯誤：{errs[:3]}")
    await ctx.close()
    # 系統字級 150%（只拍 320）
    if w == 320:
        ctx, pg, cut, errs = await open_page(br, base, theme, w, h)
        await pick_guild(pg)
        await pg.add_style_tag(content="html { font-size: 150% !important; }")
        await pg.wait_for_timeout(300)
        REPORT["checks"][f"{tag}_root150_search"] = await pg.evaluate(SEARCH_PROBE)
        await shot(pg, f"{tag}_04_root150")
        await ctx.close()


async def scene_pr6(br, base, theme, w, h):
    """PR-UX-6：用詞（模式選單完整名稱、展開畫面空狀態）＋ 字級跟著根字級（150%）"""
    tag = f"{theme}_{w}"
    await scene_pr2(br, base, theme, w, h)      # 搜尋框 + 模式選單（名稱變長也不能疊）+ 320 的 150%
    # 空狀態：沒有歌時展開畫面左上角不該寫「正在播放」
    ctx, pg, cut, errs = await open_page(br, base, theme, w, h)
    await pick_guild(pg)
    await pg.evaluate("async () => { try { await API.stop(); } catch (e) {} }"); await pg.wait_for_timeout(1500)
    await pg.evaluate("() => openNpView()"); await pg.wait_for_timeout(700)
    REPORT["checks"][f"{tag}_np_empty_kicker"] = await pg.evaluate("() => document.querySelector('.np-kicker').textContent.trim() + ' / ' + document.getElementById('songTitle').textContent.trim()")
    await shot(pg, f"{tag}_05_np_empty")
    await ctx.close()
    # 根字級 150%：文字要跟著變大（rem），版面不能爆
    ctx, pg, cut, errs = await open_page(br, base, theme, w, h)
    await ensure_playing(pg)
    base_px = await pg.evaluate("() => [parseFloat(getComputedStyle(document.body).fontSize), parseFloat(getComputedStyle(document.getElementById('searchInput')).fontSize), parseFloat(getComputedStyle(document.querySelector('.list-item .item-title') || document.body).fontSize)]")
    await pg.add_style_tag(content="html { font-size: 150% !important; }")
    await pg.wait_for_timeout(400)
    big_px = await pg.evaluate("() => [parseFloat(getComputedStyle(document.body).fontSize), parseFloat(getComputedStyle(document.getElementById('searchInput')).fontSize), parseFloat(getComputedStyle(document.querySelector('.list-item .item-title') || document.body).fontSize)]")
    hscroll = await pg.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
    REPORT["checks"][f"{tag}_root150_font_px"] = {"body/search/item 100%": base_px, "150%": big_px, "h_overflow_px": hscroll}
    if hscroll > 1:
        problem(f"{tag} 150% 字級出現橫向捲動 {hscroll}px")
    await shot(pg, f"{tag}_06_root150_home")
    if errs:
        problem(f"{tag} 頁面錯誤：{errs[:3]}")
    await ctx.close()



BLUR_PROBE = """() => { const f = el => el ? (getComputedStyle(el).backdropFilter || getComputedStyle(el).webkitBackdropFilter || 'none') : null;
  return { player_bar: f(document.querySelector('.player-bar')), modal: f(document.querySelector('#editModal .modal')),
           header: f(document.querySelector('.app-header')), card: f(document.querySelector('.glass:not(.modal)')),
           bar_bg: getComputedStyle(document.querySelector('.player-bar')).backgroundColor }; }"""

FRAME_JS = """async (ms) => { const t = []; let last = 0; const end = performance.now() + ms;
  await new Promise(res => { const f = (now) => { if (last) t.push(now - last); last = now; if (now < end) requestAnimationFrame(f); else res(); }; requestAnimationFrame(f); });
  t.sort((a, b) => a - b); const avg = t.reduce((a, b) => a + b, 0) / t.length;
  return { frames: t.length, avg: +avg.toFixed(2), p95: +t[Math.floor(t.length * .95)].toFixed(2), over50: t.filter(x => x > 50).length }; }"""


def trace_cost(raw):
    """合成 / 繪製執行緒（VizCompositor、GPU、Compositor、Raster）上的總工作時間（ms）——模糊的成本在這裡，不在主執行緒"""
    ev = json.loads(raw)
    ev = ev["traceEvents"] if isinstance(ev, dict) else ev
    names = {}
    for e in ev:
        if e.get("ph") == "M" and e.get("name") == "thread_name":
            names[(e["pid"], e["tid"])] = e["args"]["name"]
    want = ("VizCompositorThread", "CrGpuMain", "Compositor", "CompositorTileWorker", "CrRendererMain")
    tot = {k: 0.0 for k in want}
    # 只算每條執行緒最外層的 X 事件（避免巢狀重複算）
    by = {}
    for e in ev:
        if e.get("ph") != "X" or "dur" not in e:
            continue
        n = names.get((e["pid"], e["tid"]), "")
        n = next((k for k in want if n.startswith(k)), None)
        if n:
            by.setdefault((e["pid"], e["tid"], n), []).append((e["ts"], e["ts"] + e["dur"]))
    for (pid, tid, n), iv in by.items():
        iv.sort(); end = -1
        for s, t in iv:
            if s >= end:
                tot[n] += (t - s) / 1000; end = t
            elif t > end:
                tot[n] += (t - end) / 1000; end = t
    res = {k: round(v, 1) for k, v in tot.items()}
    res["paint_events"] = sum(1 for e in ev if e.get("name") == "Paint" and e.get("ph") in ("X", "B"))
    return res


async def perf_run(pg, ctx, br=None):
    """4× CPU 節流下：捲動清單 + 展開 / 收合播放畫面，量 rAF 幀間隔 + 合成 / 繪製執行緒總工時（tracing）"""
    cdp = await ctx.new_cdp_session(pg)
    await cdp.send("Emulation.setCPUThrottlingRate", {"rate": 4})
    out = {}
    if br is not None:
        await br.start_tracing(page=pg, categories=["toplevel", "viz", "gpu", "cc", "disabled-by-default-devtools.timeline"])
    try:
        await pg.mouse.move(700, 450)
        meas = asyncio.ensure_future(pg.evaluate(FRAME_JS, 3000))
        for i in range(30):
            await pg.mouse.wheel(0, 120 if (i // 10) % 2 == 0 else -120); await pg.wait_for_timeout(90)
        out["scroll"] = await meas
        meas = asyncio.ensure_future(pg.evaluate(FRAME_JS, 4000))
        for _ in range(3):
            await pg.evaluate("() => openNpView()"); await pg.wait_for_timeout(650)
            await pg.evaluate("() => closeNpView()"); await pg.wait_for_timeout(650)
        out["np_toggle"] = await meas
    finally:
        await cdp.send("Emulation.setCPUThrottlingRate", {"rate": 1})
        if br is not None:
            out["thread_ms"] = trace_cost(await br.stop_tracing())
    return out


async def scene_pr7(br, base, theme, w, h):
    """PR-UX-7：假玻璃 + 播放列 / 對話框小範圍真模糊；低效能、減少動態、觸控時一律關"""
    tag = f"{theme}_{w}"
    ctx, pg, cut, errs = await open_page(br, base, theme, w, h)
    await ensure_playing(pg)
    for i in range(8):
        await pg.evaluate(f"() => API.queueAdd('https://www.youtube.com/watch?v=Q{i:010d}', '捲動用 {i}')")
    await pg.wait_for_timeout(800)
    REPORT["checks"][f"{tag}_blur"] = await pg.evaluate(BLUR_PROBE)
    await shot(pg, f"{tag}_01_home")
    await pg.evaluate("() => window.scrollTo(0, 400)"); await pg.wait_for_timeout(300)
    await shot(pg, f"{tag}_02_scrolled_bar")
    await pg.evaluate("() => window.scrollTo(0, 0)")
    await pg.evaluate("() => openNpView()"); await pg.wait_for_timeout(700)
    await shot(pg, f"{tag}_03_np_open")
    await pg.evaluate("() => closeNpView()"); await pg.wait_for_timeout(500)
    first = await pg.query_selector("#playlistList .list-item .btn-edit")
    if first:
        await first.click(); await pg.wait_for_timeout(600)
        REPORT["checks"][f"{tag}_blur_modal_open"] = await pg.evaluate(BLUR_PROBE)
        await shot(pg, f"{tag}_04_edit_modal")
        await pg.keyboard.press("Escape"); await pg.wait_for_timeout(300)
    # 低效能：真模糊要關
    await pg.evaluate("() => document.documentElement.classList.add('low-power')"); await pg.wait_for_timeout(200)
    REPORT["checks"][f"{tag}_blur_low_power"] = await pg.evaluate(BLUR_PROBE)
    await shot(pg, f"{tag}_05_low_power")
    await pg.evaluate("() => document.documentElement.classList.remove('low-power')")
    # 4× CPU 節流（只量桌面：手機本來就不開真模糊）：有真模糊 vs 同一頁強制關掉真模糊
    if w >= 1024:
        on = await perf_run(pg, ctx, br)
        await pg.add_style_tag(content=".player-bar, .modal { backdrop-filter: none !important; -webkit-backdrop-filter: none !important; }")
        await pg.wait_for_timeout(300)
        off = await perf_run(pg, ctx, br)
        REPORT["checks"][f"{tag}_perf_4x"] = {"real_blur": on, "no_blur": off}
    if errs:
        problem(f"{tag} 頁面錯誤：{errs[:3]}")
    await ctx.close()
    # prefers-reduced-motion：真模糊要關
    if w >= 1024:
        ctx2 = await br.new_context(viewport={"width": w, "height": h}, color_scheme=theme, reduced_motion="reduce", locale="zh-TW")
        await ctx2.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
        pg2 = await ctx2.new_page()
        await pg2.add_init_script(f"try{{localStorage.setItem('theme','{theme}')}}catch(e){{}}")
        await pg2.goto(base + "/login", wait_until="domcontentloaded")
        await pg2.fill("#key", OWNER); await pg2.click("button[type=submit]")
        await pg2.wait_for_function("() => !location.pathname.includes('/login')", timeout=10000)
        await pg2.wait_for_timeout(1200)
        REPORT["checks"][f"{tag}_blur_reduced_motion"] = await pg2.evaluate(BLUR_PROBE)
        await ctx2.close()



GLOW_CONTRAST = """() => {
  const cs = getComputedStyle(document.documentElement);
  const parse = (s) => { const d = document.createElement('div'); d.style.color = s.trim(); document.body.appendChild(d);
    const m = getComputedStyle(d).color.match(/[\\d.]+/g).map(Number); d.remove(); return m; };
  const over = (fg, bg) => { const a = fg.length > 3 ? fg[3] : 1; return [0, 1, 2].map(i => fg[i] * a + bg[i] * (1 - a)); };
  const lum = (c) => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }; return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return +((Math.max(x, y) + .05) / (Math.min(x, y) + .05)).toFixed(2); };
  const bg = parse(cs.getPropertyValue('--bg'));
  const ga = cs.getPropertyValue('--glow-a'), gb = cs.getPropertyValue('--glow-b');
  const spots = {};
  // 最亮的點 = 光暈中心（完整透明度）；兩個中心不重疊，再保守地把兩個疊在一起也算一次
  if (ga) spots.pink_center = over(parse(ga), bg);
  if (gb) spots.cyan_center = over(parse(gb), bg);
  // 整個畫面取樣（跟 CSS 同樣的兩個橢圓：60×45vmax @ 12% -8%、55×45vmax @ 100% 105%，70% 處淡到透明），找最亮的一點
  if (ga && gb) {
    const W = innerWidth, H = innerHeight, vm = Math.max(W, H), A = parse(ga), B = parse(gb);
    const al = (x, y, cx, cy, rx, ry, a) => a * Math.max(0, 1 - Math.hypot((x - cx) / rx, (y - cy) / ry) / .7);
    let best = bg, bl = lum(bg);
    for (let x = 0; x <= W; x += W / 60) for (let y = 0; y <= H; y += H / 60) {
      let c = over([A[0], A[1], A[2], al(x, y, .12 * W, -.08 * H, .6 * vm, .45 * vm, A[3])], bg);
      c = over([B[0], B[1], B[2], al(x, y, W, 1.05 * H, .55 * vm, .45 * vm, B[3])], c);
      if (lum(c) > bl) { bl = lum(c); best = c; }
    }
    spots.brightest_in_viewport = best;
  }
  const card = c => over(parse(cs.getPropertyValue('--glass')), c);
  const out = { glow_layer: getComputedStyle(document.body, '::before').backgroundImage !== 'none', spots: {} };
  for (const [k, c] of Object.entries(spots)) {
    out.spots[k] = { rgb: c.map(Math.round) };
    for (const v of ['--text', '--sub', '--faint', '--accent'])
      out.spots[k][v] = { on_glow: ratio(over(parse(cs.getPropertyValue(v)), c), c), on_card_over_glow: ratio(over(parse(cs.getPropertyValue(v)), card(c)), card(c)) };
  }
  return out; }"""


async def scene_pr9(br, base, theme, w, h):
    """純黑主題淡光暈：首頁、展開畫面、編輯對話框；光暈最亮處的文字對比；4× 節流合成成本（光暈有 vs 無）"""
    tag = f"{theme}_{w}"
    ctx, pg, cut, errs = await open_page(br, base, theme, w, h)
    await ensure_playing(pg)
    for i in range(8):
        await pg.evaluate(f"() => API.queueAdd('https://www.youtube.com/watch?v=G{i:010d}', '捲動用 {i}')")
    await pg.wait_for_timeout(800)
    REPORT["checks"][f"{tag}_glow_contrast"] = await pg.evaluate(GLOW_CONTRAST)
    await shot(pg, f"{tag}_01_home")
    await pg.evaluate("() => openNpView()"); await pg.wait_for_timeout(800)
    await shot(pg, f"{tag}_02_np_open")
    await pg.evaluate("() => closeNpView()"); await pg.wait_for_timeout(500)
    first = await pg.query_selector("#playlistList .list-item .btn-edit")
    if first:
        await first.click(); await pg.wait_for_timeout(600)
        await shot(pg, f"{tag}_03_edit_modal")
        await pg.keyboard.press("Escape"); await pg.wait_for_timeout(300)
    if w >= 1024:
        on = await perf_run(pg, ctx, br)
        await pg.add_style_tag(content="body::before { display: none !important; } .np-view { background-image: none !important; }")
        await pg.wait_for_timeout(300)
        off = await perf_run(pg, ctx, br)
        REPORT["checks"][f"{tag}_perf_4x"] = {"glow": on, "no_glow": off}
        # 捲動時有沒有重畫光暈：開 paint flashing 不好量 → 用 layer 數 + 主執行緒 Paint 事件數比對（上面 thread_ms 已含）
    if errs:
        problem(f"{tag} 頁面錯誤：{errs[:3]}")
    await ctx.close()



AXE = next((p for p in ("/workspace/t16-work/node_modules/axe-core/axe.min.js", "/workspace/music-bot-ui-audit/axe.min.js") if os.path.exists(p)), None)


async def run_axe(pg):
    if not AXE:
        return None
    await pg.add_script_tag(path=AXE)
    r = await pg.evaluate("""async () => { const r = await axe.run(document, { resultTypes: ['violations'] });
      return r.violations.map(v => ({ id: v.id, impact: v.impact, n: v.nodes.length, t: v.nodes.slice(0, 3).map(n => n.target.join(' ')) })); }""")
    return r


# 純白 / 純黑主題：主要文字色對底色、選單底色的對比（AA 文字 ≥ 4.5）
TOKEN_CONTRAST = """() => {
  const cs = getComputedStyle(document.documentElement);
  const parse = (s) => { s = s.trim(); const d = document.createElement('div'); d.style.color = s; document.body.appendChild(d);
    const m = getComputedStyle(d).color.match(/[\\d.]+/g).map(Number); d.remove(); return m; };
  const over = (fg, bg) => { const a = fg.length > 3 ? fg[3] : 1; return [0, 1, 2].map(i => fg[i] * a + bg[i] * (1 - a)); };
  const lum = (c) => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }; return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return +((Math.max(x, y) + .05) / (Math.min(x, y) + .05)).toFixed(2); };
  const bg = parse(cs.getPropertyValue('--bg')), pop = over(parse(cs.getPropertyValue('--pop-bg')), bg);
  const card = over(parse(cs.getPropertyValue('--glass')), bg);
  const out = { bg: cs.getPropertyValue('--bg').trim(), body_bg: getComputedStyle(document.body).backgroundColor };
  for (const v of ['--text', '--sub', '--faint', '--accent', '--accent-2', '--danger', '--success', '--warning']) {
    const c = over(parse(cs.getPropertyValue(v)), bg);
    out[v] = { on_bg: ratio(c, bg), on_card: ratio(c, card), on_pop: ratio(c, pop) };
  }
  out.card_border_vs_bg = ratio(over(parse(cs.getPropertyValue('--glass-border')), bg), bg);
  out.card_fill_vs_bg = ratio(card, bg);
  return out; }"""


async def scene_pr8(br, base, theme, w, h):
    """純白 / 純黑主題：首頁、展開畫面、設定選單、對話框、登入頁；axe 對比 + 色票對比"""
    tag = f"{theme}_{w}"
    ctx, pg, cut, errs = await open_page(br, base, theme, w, h, bypass_csp=True)
    await ensure_playing(pg)
    c = REPORT["checks"]
    c[f"{tag}_tokens"] = await pg.evaluate(TOKEN_CONTRAST)
    c[f"{tag}_theme_color_meta"] = await pg.evaluate("() => document.querySelector('meta[name=theme-color]').content")
    await shot(pg, f"{tag}_01_home")
    c[f"{tag}_axe_home"] = await run_axe(pg)
    await pg.click("#btnSettings"); await pg.wait_for_timeout(350)
    await shot(pg, f"{tag}_02_settings_menu")
    await pg.keyboard.press("Escape"); await pg.wait_for_timeout(200)
    first = await pg.query_selector("#playlistList .list-item .btn-edit")
    if first:
        await first.click(); await pg.wait_for_timeout(600)
        await shot(pg, f"{tag}_03_edit_modal")
        await pg.keyboard.press("Escape"); await pg.wait_for_timeout(300)
    await pg.evaluate("() => openNpView()"); await pg.wait_for_timeout(800)
    await shot(pg, f"{tag}_04_np_open")
    c[f"{tag}_axe_np"] = await run_axe(pg)
    await pg.evaluate("() => closeNpView()"); await pg.wait_for_timeout(400)
    if errs:
        problem(f"{tag} 頁面錯誤：{errs[:3]}")
    await ctx.close()
    # 登入頁（自己的 inline 色票）
    ctx = await br.new_context(viewport={"width": w, "height": h}, color_scheme=theme, locale="zh-TW", is_mobile=w < 600, has_touch=w < 600, device_scale_factor=2 if w < 600 else 1)
    await ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
    pg = await ctx.new_page()
    await pg.add_init_script(f"try{{localStorage.setItem('theme','{theme}')}}catch(e){{}}")
    await pg.goto(base + "/login", wait_until="domcontentloaded"); await pg.wait_for_timeout(500)
    c[f"{tag}_login_bg"] = await pg.evaluate("() => getComputedStyle(document.body).backgroundColor")
    await shot(pg, f"{tag}_05_login")
    await ctx.close()



async def tab_walk(pg, start, stop_sel, limit=80):
    """從 start 開始按 Tab，數到 stop_sel 要按幾次（到不了回 None）；同時記錄有沒有停在看不到 / 收合畫面裡的元素"""
    await pg.focus(start)
    hidden_hits = 0
    for i in range(1, limit + 1):
        await pg.keyboard.press("Tab")
        info = await pg.evaluate("""(sel) => { const a = document.activeElement; const r = a.getBoundingClientRect();
          return { hit: a.matches(sel), hidden: !!a.closest('#npView') && !npOpen, off: r.bottom < 0 || r.top > innerHeight }; }""", stop_sel)
        if info["hidden"]:
            hidden_hits += 1
        if info["hit"]:
            return i, hidden_hits
    return None, hidden_hits


async def scene_pr3(br, base, theme, w, h):
    tag = f"{theme}_{w}"
    ctx, pg, cut, errs = await open_page(br, base, theme, w, h, bypass_csp=True)
    await ensure_playing(pg)
    await pg.wait_for_timeout(800)
    c = REPORT["checks"]
    c[f"{tag}_tabs_search_to_play"] = await tab_walk(pg, "#searchInput", "#btnPlay")
    # 搜尋結果用鍵盤選
    await pg.fill("#searchInput", "測試")
    await pg.keyboard.press("Enter")
    try:
        await pg.wait_for_selector(".search-result-item", timeout=8000)
        await pg.focus("#searchInput")
        await pg.keyboard.press("ArrowDown")
        c[f"{tag}_search_arrowdown_focuses_result"] = await pg.evaluate("() => document.activeElement.classList.contains('search-result-item')")
        c[f"{tag}_search_result_focusable"] = await pg.evaluate("() => document.querySelector('.search-result-item').tabIndex === 0")
        await shot(pg, f"{tag}_01_search_keyboard")
        await pg.keyboard.press("Escape")
    except Exception as e:
        c[f"{tag}_search"] = f"no results: {e}"[:120]
    await pg.fill("#searchInput", "")
    await pg.evaluate("() => { el.searchResults.innerHTML = ''; document.activeElement.blur(); }")
    # 編輯窗：焦點鎖在裡面、關閉還原
    await pg.evaluate("() => document.querySelector('.tab-btn[data-tab=\"playlist\"], #tabBtnPlaylist') && document.querySelector('.tab-btn[data-tab=\"playlist\"], #tabBtnPlaylist').click()")
    eb = pg.locator("#playlistList .list-item .btn-edit").first
    if await eb.count():
        await eb.focus()
        await pg.keyboard.press("Enter")
        await pg.wait_for_timeout(300)
        seq = []
        for _ in range(6):
            await pg.keyboard.press("Tab")
            seq.append(await pg.evaluate("() => document.activeElement.id || document.activeElement.className"))
        c[f"{tag}_edit_modal_tab_cycle"] = seq
        await shot(pg, f"{tag}_02_edit_modal")
        await pg.keyboard.press("Escape")
        await pg.wait_for_timeout(200)
        c[f"{tag}_edit_modal_focus_returns"] = await pg.evaluate("() => document.activeElement.classList.contains('btn-edit')")
    c[f"{tag}_axe_home"] = await run_axe(pg)
    await shot(pg, f"{tag}_03_home")
    # 展開畫面
    await pg.evaluate("() => openNpView()"); await pg.wait_for_timeout(700)
    c[f"{tag}_axe_np"] = await run_axe(pg)
    await shot(pg, f"{tag}_04_np_open")
    if errs:
        problem(f"{tag} 頁面錯誤：{errs[:3]}")
    await ctx.close()


async def sse_release_check(br, base):
    """背景 60 秒 → SSE 關閉；回前景 → 重連（用 Playwright clock 快轉，不必真的等 60 秒）"""
    ctx = await br.new_context(viewport={"width": 1440, "height": 900})

    async def guard(route):
        u = route.request.url
        if u.startswith(base):
            return await route.continue_()
        host = u.split("/")[2] if "://" in u else u[:40]
        BLOCKED[host] = BLOCKED.get(host, 0) + 1
        return await route.abort()

    await ctx.route("**/*", guard)
    pg = await ctx.new_page()
    await pg.clock.install()
    await pg.add_init_script(ES_PROBE + """
      window.__hid = false;
      Object.defineProperty(Document.prototype, 'hidden', { configurable: true, get() { return window.__hid; } });
      Object.defineProperty(Document.prototype, 'visibilityState', { configurable: true, get() { return window.__hid ? 'hidden' : 'visible'; } });""")
    await pg.goto(base + "/login")
    await pg.fill("#key", OWNER)
    await pg.click("button[type=submit]")
    await pg.wait_for_function("() => !location.pathname.includes('/login')", timeout=10000)
    await pick_guild(pg)
    await pg.wait_for_function("() => (window.__es || []).some(s => s.readyState === 1)", timeout=10000)
    live = "() => (window.__es || []).filter(s => s.readyState !== 2).length"
    hide = "(h) => { window.__hid = h; document.dispatchEvent(new Event('visibilitychange')); }"
    r = {"start": await pg.evaluate(live)}
    await pg.evaluate(hide, True)
    await pg.clock.fast_forward("00:30")
    await pg.evaluate(hide, False)
    r["after_30s_hidden_then_visible"] = await pg.evaluate(live)
    r["opened_after_quick_switch"] = await pg.evaluate("() => window.__es.length")
    await pg.evaluate(hide, True)
    await pg.clock.fast_forward("01:05")
    r["after_65s_hidden"] = await pg.evaluate(live)
    await pg.evaluate(hide, False)
    await pg.wait_for_timeout(1500)
    r["after_visible_again"] = await pg.evaluate(live)
    r["open_after_visible_again"] = await pg.evaluate("() => (window.__es || []).filter(s => s.readyState === 1).length")
    REPORT["checks"]["sse_background_release"] = r
    await ctx.close()


# PR-UX-5：實際點擊範圍（元素本身 ∪ 透明 ::before 延伸）
TOUCH_PROBE = """() => {
  const hit = (el) => { const r = el.getBoundingClientRect(); const b = getComputedStyle(el, '::before');
    let w = r.width, h = r.height;
    if (b.content && b.content !== 'none' && b.position === 'absolute') {
      const px = v => parseFloat(v) || 0;
      w = Math.max(w, r.width - px(b.left) - px(b.right)); h = Math.max(h, r.height - px(b.top) - px(b.bottom));
      if (b.height && b.height.endsWith('px') && b.top !== 'auto') h = Math.max(h, px(b.height)); }
    return [Math.round(w), Math.round(h)]; };
  const out = {};
  for (const [k, sel] of [['search_submit', '.btn-search'], ['src_btn', '.search-src-btn'], ['gear', '#btnSettings'], ['item_btn', '.list-item .item-btn']]) {
    const el = document.querySelector(sel); if (el && el.offsetParent) out[k] = hit(el); }
  return out; }"""
CLS_INIT = "window.__cls = 0; try { new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__cls += e.value; }).observe({type: 'layout-shift', buffered: true}); } catch (e) {}"


async def scene_pr5(br, base, theme, w, h):
    tag = f"{theme}_{w}"
    ctx, pg, cut, errs = await open_page(br, base, theme, w, h)
    await pg.evaluate(CLS_INIT)          # 登入後的主頁才算（open_page 已等 1.5 秒；從這裡量之後的跳動）
    await ensure_playing(pg)
    await pg.wait_for_timeout(800)
    REPORT["checks"][f"{tag}_cls_after_ready"] = round(await pg.evaluate("() => window.__cls"), 4)
    REPORT["checks"][f"{tag}_touch"] = await pg.evaluate(TOUCH_PROBE)
    REPORT["checks"][f"{tag}_header_h"] = await pg.evaluate("() => document.querySelector('.app-header').getBoundingClientRect().height")
    await pg.click("#btnSettings"); await pg.wait_for_timeout(350)
    await shot(pg, f"{tag}_01_settings_menu")
    if await pg.query_selector("#btnLowPower"):
        states = [await pg.evaluate("() => document.getElementById('lpState').textContent")]
        await pg.click("#btnLowPower"); await pg.wait_for_timeout(300)
        states.append(await pg.evaluate("() => document.getElementById('lpState').textContent"))
        REPORT["checks"][f"{tag}_lowpower_on"] = await pg.evaluate("""() => ({ html: document.documentElement.classList.contains('low-power'),
            menu_open: !document.getElementById('setMenu').hidden, eq_active: document.getElementById('equalizer').classList.contains('active'),
            playing: state.isPlaying, stored: localStorage.getItem('mb_lowpower') })""")
        await shot(pg, f"{tag}_02_lowpower_on")
        await pg.click("#btnLowPower"); await pg.wait_for_timeout(200)
        states.append(await pg.evaluate("() => document.getElementById('lpState').textContent"))
        await pg.click("#btnLowPower"); await pg.wait_for_timeout(200)
        states.append(await pg.evaluate("() => document.getElementById('lpState').textContent"))
        REPORT["checks"][f"{tag}_lowpower_cycle"] = states
    else:
        REPORT["checks"][f"{tag}_lowpower_on"] = "沒有切換列（只有 ?lowpower=1 網址參數）"
    await pg.keyboard.press("Escape")
    if errs:
        problem(f"{tag} 頁面錯誤：{errs[:3]}")
    await ctx.close()



async def main():
    proc, base = start_sim()
    try:
        async with async_playwright() as p:
            # UXSHOT_HEADED=1：有畫面的瀏覽器（軟體繪製），量 PR-UX-7 幀時才反映真正的合成 / 模糊成本（headless 的 rAF 不等繪製）
            br = await p.chromium.launch(headless=not os.getenv("UXSHOT_HEADED"))
            sizes = [(1440, 900), (390, 844)] + ([(320, 640)] if PR in ("pr2", "pr6") else [])
            if os.getenv("UXSHOT_QUICK"):   # 除錯用：UXSHOT_QUICK=320 只拍深色 320
                q = os.getenv("UXSHOT_QUICK")
                sizes = [x for x in sizes if str(x[0]) == q] or sizes[:1]
            for theme in (("dark",) if (os.getenv("UXSHOT_QUICK") or PR == "pr9") else ("dark", "light")):
                for w, h in sizes:
                    await globals()["scene_" + PR](br, base, theme, w, h)
            if PR == "pr1":
                await sse_release_check(br, base)
            await br.close()
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
    REPORT["blocked_external_hosts"] = BLOCKED
    with open(os.path.join(OUT, "report.json"), "w", encoding="utf-8") as f:
        json.dump(REPORT, f, ensure_ascii=False, indent=1)
    print(json.dumps(REPORT, ensure_ascii=False, indent=1))
    sys.exit(1 if REPORT["problems"] else 0)


if __name__ == "__main__":
    asyncio.run(main())
