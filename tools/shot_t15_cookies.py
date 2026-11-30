"""T-15 第 4 項：面板「YouTube cookies」上傳截圖（本機 sim.py；所有外網含 discord.com / YouTube 都攔掉，
cookies 實測在 sim 裡是假的）。用法：python tools/shot_t15_cookies.py [輸出資料夾]"""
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
OUT = sys.argv[1] if len(sys.argv) > 1 else "/workspace/t15-cookies-shots"
OWNER = "OWNER-TOKEN-TEST"
os.makedirs(OUT, exist_ok=True)
FUT = int(time.time()) + 200 * 86400
FAKE = "假的值-only-for-screenshot"


def cookies(login=True, fail=False):
    rows = ["# Netscape HTTP Cookie File", "",
            f".youtube.com\tTRUE\t/\tTRUE\t{FUT}\tSID\t{FAKE}",
            f".youtube.com\tTRUE\t/\tTRUE\t{FUT}\t__Secure-1PSID\t{FAKE}"]
    if login:
        rows.append(f".youtube.com\tTRUE\t/\tTRUE\t{FUT}\tLOGIN_INFO\t{'SIMFAIL' if fail else FAKE}")
    return ("\n".join(rows) + "\n").encode()


def start_sim():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    data = tempfile.mkdtemp(prefix="v6sim-")
    master = os.path.join(data, "cookies.txt")
    with open(master, "wb") as f:
        f.write(cookies(login=False))
    os.chmod(master, 0o600)
    now = time.time()
    with open(os.path.join(data, "selfcheck.json"), "w", encoding="utf-8") as f:
        json.dump({"cookie_health": {"bad": True, "since": now - 5400, "reason": "bot_check", "alerts": 1,
                                     "last_alert": now - 5400},
                   "last_result": {"ts": now - 3 * 3600, "ok": False, "problems": ["resolve_fail"]}}, f)
    env = dict(os.environ, SIM_PORT=str(port), SIM_SONG_LEN="180", SIM_DATA=data, YTDLP_COOKIES=master,
               SIM_COOKIE_TEST_SECS="1.5", PYTHONIOENCODING="utf-8")
    log = open(os.path.join(data, "sim.log"), "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "tools", "sim.py")], cwd=ROOT, env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(160):
        if proc.poll() is not None:
            raise RuntimeError(f"模擬器啟動失敗（看 {log.name}）")
        try:
            urllib.request.urlopen(urllib.request.Request(base + "/login", headers={"Host": "localhost"}), timeout=2)
            return proc, base, data, master
        except Exception:
            time.sleep(0.25)
    proc.kill()
    raise RuntimeError("模擬器沒有回應")


BLOCKED = []


async def main():
    proc, base, data, master = start_sim()

    async def guard(route):
        u = route.request.url
        if u.startswith(base):
            return await route.continue_()
        BLOCKED.append(u.split("/")[2])
        return await route.abort()

    files = {n: os.path.join(data, n) for n in ("good.txt", "nologin.txt", "fail.txt")}
    for n, raw in (("good.txt", cookies()), ("nologin.txt", cookies(login=False)), ("fail.txt", cookies(fail=True))):
        with open(files[n], "wb") as f:
            f.write(raw)
    try:
        async with async_playwright() as p:
            br = await p.chromium.launch(headless=True)
            for theme, w, h in (("dark", 1440, 900), ("light", 1440, 900), ("dark", 390, 844)):
                ctx = await br.new_context(viewport={"width": w, "height": h}, color_scheme=theme, locale="zh-TW",
                                           device_scale_factor=1)
                await ctx.route("**/*", guard)
                pg = await ctx.new_page()
                await pg.add_init_script(f"try{{localStorage.setItem('theme','{theme}')}}catch(e){{}}")
                await pg.goto(base + "/login", wait_until="domcontentloaded")
                await pg.fill("#key", OWNER)
                await pg.click("button[type=submit]")
                await pg.wait_for_function("() => !location.pathname.includes('/login')", timeout=8000)
                await pg.wait_for_timeout(1200)
                tag = f"{theme}-{w}"
                # 1. 齒輪選單（有問題時 YouTube cookies 那一列有小黃點）→ 打開子選單看狀態
                await pg.click("#btnSettings")
                await pg.wait_for_timeout(300)
                await pg.click("#btnCookies")
                await pg.wait_for_selector("#cookiesPop:not([hidden])")
                await pg.wait_for_timeout(700)
                await pg.screenshot(path=os.path.join(OUT, f"1-status-{tag}.png")); print("1", tag, flush=True)
                if w < 800 and theme == "dark":
                    pass
                # 2. 缺 LOGIN_INFO → 擋下並出現「仍要換上」
                await pg.set_input_files("#ckFile", files["nologin.txt"])
                await pg.wait_for_selector("#ckForceRow:not([hidden])", timeout=5000)
                await pg.wait_for_timeout(300)
                await pg.screenshot(path=os.path.join(OUT, f"2-no-login-info-{tag}.png")); print("2", tag, flush=True)
                if theme == "dark" and w > 800:
                    # 3. 測試中 → 4. 測試沒過（仍被要求機器人驗證，主檔沒動）
                    await pg.set_input_files("#ckFile", files["fail.txt"])
                    await pg.wait_for_timeout(350)
                    await pg.screenshot(path=os.path.join(OUT, f"3-testing-{tag}.png")); print("3", tag, flush=True)
                    await pg.wait_for_function("() => /機器人驗證/.test(document.getElementById('ckMsg').textContent)", timeout=10000)
                    await pg.wait_for_timeout(300)
                    await pg.screenshot(path=os.path.join(OUT, f"4-test-failed-{tag}.png")); print("4", tag, flush=True)
                    # 貼上文字的樣子
                    await pg.click("#ckPasteBox summary")
                    await pg.fill("#ckText", "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1790000000\tLOGIN_INFO\t••••")
                    await pg.wait_for_timeout(300)
                    await pg.screenshot(path=os.path.join(OUT, f"5-paste-{tag}.png")); print("5", tag, flush=True)
                    await pg.fill("#ckText", "")
                    await pg.click("#ckPasteBox summary")
                # 6. 正確的檔案 → 測試通過、換上
                await pg.set_input_files("#ckFile", files["good.txt"])
                await pg.wait_for_function("() => /已換上/.test(document.getElementById('ckMsg').textContent)", timeout=10000)
                await pg.wait_for_timeout(11000 if w > 800 and theme == "dark" else 400)   # 等 10 秒輪詢把狀態更新成新主檔
                await pg.screenshot(path=os.path.join(OUT, f"6-replaced-{tag}.png")); print("6", tag, flush=True)
                # 換回缺 LOGIN_INFO 的主檔，下一輪重新開始
                with open(master, "wb") as f:
                    f.write(cookies(login=False))
                await ctx.close()
            await br.close()
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except Exception:
            proc.kill()
    print("blocked hosts:", sorted(set(BLOCKED)))


asyncio.run(main())
