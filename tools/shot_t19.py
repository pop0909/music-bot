"""t19 截圖（本機 sim.py；所有外網含 discord.com / YouTube / ytimg 都攔掉）：
1. 擁有者 vs 朋友的「機器人狀態」（朋友看不到版本 / CPU / 記憶體 / ffmpeg）
2. 網頁操作逾時 → ⏳ 處理中提示（/api/queue/add 用路由回 202 pending）
3. CSP：主頁 / 登入頁 / 成員頁沒有任何 CSP 違規、頭像載入失敗的備援（data-err）仍有效
用法：python tools/shot_t19.py [輸出資料夾]"""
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

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = sys.argv[1] if len(sys.argv) > 1 else "/workspace/t19-shots"
OWNER = "OWNER-TOKEN-TEST"
os.makedirs(OUT, exist_ok=True)
BLOCKED = set()
PROBLEMS = []


def start_sim():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    data = tempfile.mkdtemp(prefix="v6sim-t19-")
    os.environ["DISCORD_TOKEN"] = "x"
    sys.path.insert(0, ROOT)
    from musicbot import extmembers
    extmembers.FILE = os.path.join(data, "ext_members.json")
    _, friend_tok = extmembers.create("阿華")
    env = dict(os.environ, SIM_PORT=str(port), SIM_SONG_LEN="180", SIM_DATA=data, PYTHONIOENCODING="utf-8")
    env.pop("YTDLP_COOKIES", None)
    log = open(os.path.join(data, "sim.log"), "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "tools", "sim.py")], cwd=ROOT, env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(160):
        if proc.poll() is not None:
            raise RuntimeError(f"模擬器啟動失敗（看 {log.name}）")
        try:
            urllib.request.urlopen(urllib.request.Request(base + "/login", headers={"Host": "localhost"}), timeout=2)
            return proc, base, friend_tok
        except Exception:
            time.sleep(0.25)
    proc.kill()
    raise RuntimeError("模擬器沒有回應")


CSP_PROBE = """window.__csp = []; document.addEventListener('securitypolicyviolation', e => window.__csp.push(e.violatedDirective + ' ' + (e.blockedURI || '') + ' ' + (e.sample || '')));"""


async def main():
    proc, base, friend_tok = start_sim()

    async def guard(route):
        u = route.request.url
        if u.startswith(base):
            return await route.continue_()
        BLOCKED.add(u.split("/")[2] if "://" in u else u[:40])
        if route.request.resource_type == "image":
            return await route.fulfill(status=404, body="")
        return await route.abort()

    try:
        async with async_playwright() as p:
            br = await p.chromium.launch(headless=True)
            for who, tok in (("owner", OWNER), ("friend", friend_tok)):
                for theme, w, h in (("dark", 1440, 900), ("light", 390, 844)):
                    ctx = await br.new_context(viewport={"width": w, "height": h}, color_scheme=theme, locale="zh-TW",
                                               is_mobile=w < 600, has_touch=w < 600)
                    await ctx.route("**/*", guard)
                    pg = await ctx.new_page()
                    errs = []
                    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
                    pg.on("pageerror", lambda e: errs.append("pageerror " + str(e)))
                    await pg.add_init_script(f"try{{localStorage.setItem('theme','{theme}')}}catch(e){{}};" + CSP_PROBE)
                    r = await pg.goto(base + "/login", wait_until="domcontentloaded")
                    if "nonce-" not in (r.headers.get("content-security-policy") or ""):
                        PROBLEMS.append("login 沒有 CSP nonce")
                    await pg.fill("#key", tok)
                    await pg.click("button[type=submit]")
                    await pg.wait_for_function("() => !location.pathname.includes('/login')", timeout=8000)
                    await pg.wait_for_timeout(1500)
                    tag = f"{who}-{theme}-{w}"
                    # 1. 機器人狀態
                    await pg.click("#btnSettings")
                    await pg.wait_for_timeout(300)
                    await pg.click("#btnStatus")
                    await pg.wait_for_selector("#statusPop:not([hidden])")
                    await pg.wait_for_timeout(1200)
                    rows = await pg.eval_on_selector_all("#statusPop dt", "els => els.map(e => e.textContent)")
                    print(tag, "狀態列：", rows, flush=True)
                    has_ver = "yt-dlp" in rows
                    if (who == "owner") != has_ver:
                        PROBLEMS.append(f"{tag} 狀態列不對：{rows}")
                    await pg.screenshot(path=os.path.join(OUT, f"1-status-{tag}.png"))
                    await pg.keyboard.press("Escape")
                    await pg.keyboard.press("Escape")
                    await pg.wait_for_timeout(300)
                    # 2. ⏳ 處理中（只拍擁有者）
                    if who == "owner":
                        async def pending(route):
                            await route.fulfill(status=202, content_type="application/json",
                                                body=json.dumps({"status": "pending", "code": "timeout",
                                                                 "message": __import__("musicbot.webcore", fromlist=["x"]).PENDING_MESSAGE}))
                        await pg.route("**/api/queue/add", pending)
                        await pg.evaluate("async () => toastAdded(await API.queueAdd('https://www.youtube.com/watch?v=AAAAAAAAAAA', '測試歌'), '測試歌')")
                        await pg.wait_for_timeout(500)
                        await pg.screenshot(path=os.path.join(OUT, f"2-pending-toast-{tag}.png"))
                        await pg.unroute("**/api/queue/add", pending)
                    # 3. 頭像載入失敗備援（CSP 下沒有 onerror= 屬性）
                    ok = await pg.evaluate("""() => new Promise(res => {
                        const b = document.createElement('button'); b.className = 'has-avatar'; b.id = '__t19av';
                        b.innerHTML = '<img data-err="avatar-badge" src="https://cdn.discordapp.com/avatars/x/broken.png">';
                        document.body.appendChild(b);
                        setTimeout(() => { const r = !b.querySelector('img') && !b.classList.contains('has-avatar'); b.remove(); res(r); }, 1500);
                    })""")
                    if not ok:
                        PROBLEMS.append(f"{tag} 頭像備援沒作用")
                    if who == "owner" and w > 800:
                        await pg.goto(base + "/members", wait_until="networkidle")
                        await pg.wait_for_timeout(800)
                        await pg.screenshot(path=os.path.join(OUT, f"3-members-csp-{tag}.png"))
                    csp = await pg.evaluate("() => window.__csp || []")
                    if csp:
                        PROBLEMS.append(f"{tag} CSP 違規：{csp}")
                    if errs:
                        PROBLEMS.append(f"{tag} console 錯誤：{errs[:5]}")
                    await ctx.close()
            await br.close()
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except Exception:
            proc.kill()
    print("blocked hosts:", sorted(BLOCKED))
    print("problems:", PROBLEMS or "無")
    return 1 if PROBLEMS else 0


sys.exit(asyncio.run(main()))
