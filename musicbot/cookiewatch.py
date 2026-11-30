"""YouTube cookies 失效偵測 → 私訊擁有者（一次）＋恢復時再通知一次

偵測來源（全部是機器人本來就在做的 yt-dlp 呼叫，走 ytdl.build_opts() → cookies「執行時複本」，永遠不碰主檔）：
- 播放 / 預先解析 / 網址失效重解析（prefetch.extract_stream）失敗或成功
- 搜尋、匯入歌單、自動推薦等其他 yt-dlp 錯誤（alerts.note_error 轉過來）
- 每日自我檢查（selfcheck.run_daily）解析測試影片

判斷：
- 「Sign in to confirm you're not a bot」、「cookies are no longer valid」→ 疑似失效。
  （「Sign in to confirm your age」是單一影片的年齡限制，不算。）
- 只出現一次可能是 YouTube 暫時擋一下：先在背景用測試影片（selfcheck._resolve_test）確認一次；
  確認也被擋、或 CONFIRM_WINDOW（10 分鐘）內累積 3 次失敗 → 判定失效，私訊擁有者。
  確認時解析成功 → 只記 log、不私訊，失敗次數歸零。
- 失效期間：每 REPEAT 秒（6 小時）最多再提醒一次；每 PROBE_EVERY 秒（30 分鐘）用測試影片試一次，
  cookies 主檔有更新（mtime / 大小變了 = 重新匯出）就馬上試。
- 任何一次 YouTube 解析成功 → 恢復；有私訊過「失效」才會私訊「已恢復」。
狀態記在 data/selfcheck.json 的 cookie_health（重啟不會重發；重啟後若仍標記失效，會再試一次看是否已恢復）。
"""
import asyncio
import os
import threading
import time

from .config import log

REPEAT = 6 * 3600            # 失效期間多久再提醒一次
PROBE_EVERY = 30 * 60        # 失效期間多久用測試影片試一次
CONFIRM_WINDOW = 10 * 60     # 這段時間內累積 CONFIRM_COUNT 次失敗 → 不必等確認，直接判定失效
CONFIRM_COUNT = 3
FLAP_GAP = 30 * 60          # 恢復後又失效：距上一則失效私訊至少隔這麼久才再私訊（避免一直跳）
CHECK_INTERVAL = 60
KEY = "cookie_health"

_lock = threading.RLock()
_mem = {"loaded": False, "bad": False}       # 記憶體裡的鏡像（成功路徑每次都會呼叫，不想每次讀檔）
_recent = []                                  # 最近的失敗時間（還沒判定失效時）
_probing = [False]
_task = [None]
_master_sig = [None]
_active = [False]            # start()（bot 就緒）之後才會私訊 / 背景確認 / 寫狀態檔；之前的失敗先記著，start 時處理
_pending = []

# 測試時可替換
send = None                  # (text) -> bool；None = alerts.alert
probe = None                 # () -> None（成功）/ 丟例外（失敗）；None = selfcheck._resolve_test


def classify(err):
    """疑似 cookies 失效 / 被當成機器人 → 原因代號；其他錯誤 → None"""
    msg = str(err or "").lower()
    if not msg:
        return None
    if "cookies are no longer valid" in msg:
        return "cookies_invalid"
    from . import ytdl
    if ytdl.is_bot_check(err):
        return "bot_check"
    return None


def _state_io():
    from . import selfcheck
    return selfcheck


def _load():
    sc = _state_io()
    with sc._lock:
        st = sc._load_state()
    rec = st.get(KEY) if isinstance(st.get(KEY), dict) else {}
    return rec


def _save(rec):
    sc = _state_io()
    with sc._lock:
        st = sc._load_state()
        st[KEY] = rec
        sc._save_state(st)


def _ensure_loaded():
    if not _mem["loaded"]:
        with _lock:
            if not _mem["loaded"]:
                _mem["bad"] = bool(_load().get("bad"))
                _mem["loaded"] = True


def is_bad():
    _ensure_loaded()
    return _mem["bad"]


def _send(text):
    fn = send
    if fn is None:
        from . import alerts
        fn = lambda t: alerts.alert(KEY, t, force=True)      # 去重由這裡自己管（6 小時）
    try:
        return bool(fn(text))
    except Exception as e:
        log.warning(f"[cookies 監控] 私訊失敗：{e!r}")
        return False


def _fmt(ts):
    from .alerts import taipei_time
    return taipei_time(ts)


def _dur(sec):
    sec = max(0, int(sec))
    if sec < 3600:
        return f"約 {max(1, sec // 60)} 分鐘"
    if sec < 86400:
        return f"約 {sec / 3600:.1f} 小時"
    return f"約 {sec / 86400:.1f} 天"


_LABEL = {"bot_check": "YouTube 要求「確認你不是機器人」",
          "cookies_invalid": "YouTube 說 cookies 已經失效（cookies are no longer valid）"}


def _bad_text(rec, now):
    from . import ytdl
    cfg = "已設定 cookies，但仍被擋 → cookies 可能過期或被登出" if ytdl.cookies_configured() else "目前沒有設定 cookies（YTDLP_COOKIES）"
    lines = [f"🍪 YouTube cookies 可能失效了：{_LABEL.get(rec.get('reason'), rec.get('reason'))}",
             f"• 開始時間：{_fmt(rec.get('since') or now)}",
             f"• 最近一次：{rec.get('context') or '未知'}",
             f"• 狀態：{cfg}"]
    if rec.get("alerts", 0) >= 1:
        lines.append(f"• 已持續 {_dur(now - (rec.get('since') or now))}，仍未恢復")
    from .selfcheck import COOKIE_FIX_HINT
    from .config import PUBLIC_URL
    lines += [COOKIE_FIX_HINT,
              f"📤 也可以直接在網頁面板上傳新的 cookies.txt：{PUBLIC_URL}（右上角齒輪 → YouTube cookies），會先測試再換上、不用重啟。",
              "恢復後會再通知你；沒恢復的話每 6 小時提醒一次。"]
    return "\n".join(lines)


def _mark_bad(reason, context, now=None):
    """判定失效：寫狀態；距上次提醒 ≥ REPEAT 就私訊。回傳是否有私訊"""
    now = time.time() if now is None else now
    with _lock:
        rec = _load()
        if not rec.get("bad"):
            rec = {"bad": True, "since": now, "reason": reason, "alerts": 0, "last_alert": 0, "fails": 0,
                   "prev_alert": float(rec.get("last_alert") or 0)}
            log.warning(f"[cookies 監控] 判定 YouTube cookies 失效（{reason}）：{context}"[:300])
        rec["fails"] = int(rec.get("fails") or 0) + 1
        rec["context"] = str(context or "")[:120]
        rec["last_fail"] = now
        _mem.update(bad=True, loaded=True)
        sent = False
        if (now - float(rec.get("last_alert") or 0) >= REPEAT
                and now - float(rec.get("prev_alert") or 0) >= FLAP_GAP):
            if _send(_bad_text(rec, now)):
                rec["last_alert"] = now
                rec["alerts"] = int(rec.get("alerts") or 0) + 1
                sent = True
        _save(rec)
        return sent


def _recover(context, now=None):
    """恢復：清掉失效標記；有私訊過失效才私訊恢復。回傳是否有私訊"""
    now = time.time() if now is None else now
    with _lock:
        rec = _load()
        _recent.clear()
        if not rec.get("bad"):
            _mem.update(bad=False, loaded=True)
            return False
        sent = False
        if rec.get("alerts"):
            text = (f"✅ YouTube cookies 已恢復正常（{str(context or '解析成功')[:80]}）\n"
                    f"• 失效期間：{_fmt(rec.get('since') or now)} 起，{_dur(now - (rec.get('since') or now))}")
            sent = _send(text)
            if not sent:
                return False        # bot 還沒就緒 → 保持失效標記，下次成功再通知
        log.info(f"[cookies 監控] YouTube 解析恢復正常：{context}"[:300])
        _save({"bad": False, "recovered_at": now, "last_alert": rec.get("last_alert", 0)})
        _mem.update(bad=False, loaded=True)
        return sent


def report_failure(err, context="", confirmed=False):
    """任何執行緒都可呼叫。疑似失效 → 確認後私訊；回傳原因代號（不是 cookies 問題 → None）
    confirmed=True：失敗的本來就是測試影片（每日自我檢查）→ 不必再確認"""
    reason = classify(err)
    if not reason:
        return None
    try:
        if getattr(err, "_cookiewatch_seen", False):
            return reason                  # 同一個例外被多層呼叫回報：只算一次
        err._cookiewatch_seen = True
    except Exception:
        pass
    if not _active[0]:
        _pending[:] = [(reason, context, confirmed)]     # 還沒就緒（或單元測試）：不連網、不寫檔
        return reason
    _handle(reason, context, confirmed)
    return reason


def _handle(reason, context, confirmed):
    now = time.time()
    if is_bad():
        _mark_bad(reason, context, now)    # 已判定失效：只更新紀錄，6 小時到了才再提醒
        return
    with _lock:
        _recent[:] = [t for t in _recent if now - t < CONFIRM_WINDOW] + [now]
        confirmed = confirmed or len(_recent) >= CONFIRM_COUNT
        start_probe = not confirmed and not _probing[0]
        if start_probe:
            _probing[0] = True
    if confirmed:
        _mark_bad(reason, context, now)
    elif start_probe:
        threading.Thread(target=_confirm, args=(reason, context), name="cookiewatch-confirm", daemon=True).start()


def _run_probe():
    fn = probe
    if fn is None:
        from . import selfcheck
        fn = selfcheck._resolve_test
    fn()


def _confirm(reason, context):
    """第一次失敗後：用測試影片再試一次"""
    try:
        try:
            _run_probe()
        except Exception as e:
            r2 = classify(e)
            if r2:
                _mark_bad(r2, f"{context}（測試影片也被擋）")
            else:
                log.info(f"[cookies 監控] 確認用的測試影片解析失敗（不是 cookies 問題，先不通知）：{e!r}"[:300])
            return
        with _lock:
            _recent.clear()
        log.info(f"[cookies 監控] 「{context}」被 YouTube 擋了一次，但測試影片解析正常：當成暫時性，不通知"[:300])
    finally:
        _probing[0] = False


def report_success(context=""):
    """YouTube 解析成功時呼叫（很便宜：沒標記失效時只看記憶體）"""
    if not _active[0]:
        _pending.clear()
        return False
    if not is_bad():
        if _recent:
            with _lock:
                _recent.clear()
        return False
    return _recover(context)


# ---------------- 背景檢查（只在失效期間真的去解析） ----------------
def _master_signature():
    from .selfcheck import master_path
    p = master_path()
    if not p:
        return None
    try:
        st = os.stat(p)                 # 只看檔案時間 / 大小，不讀內容
        return (st.st_mtime, st.st_size)
    except OSError:
        return None


def note_master_replaced():
    """面板剛換上新主檔：記下新的檔案簽章，背景迴圈就不會再當成「主檔有更新」重測一次"""
    _master_sig[0] = _master_signature()


def _probe_and_update(why):
    try:
        _run_probe()
    except Exception as e:
        r = classify(e)
        if r:
            _mark_bad(r, f"定期檢查（{why}）仍被擋")
        else:
            log.info(f"[cookies 監控] 定期檢查（{why}）解析失敗，不是 cookies 問題：{e!r}"[:300])
        return False
    report_success(f"定期檢查（{why}）解析測試影片成功")
    return True


def _check_master_after_change():
    """主檔換了（重新匯出）：馬上看有沒有 LOGIN_INFO / 被 yt-dlp 覆寫（只讀名稱與標頭；同一種問題 24 小時私訊一次）"""
    try:
        from . import selfcheck
        problems = selfcheck.check_cookies()
        if problems:
            log.warning("[cookies 監控] 更新後的 cookies 主檔有問題：" + "；".join(t for _, t in problems))
            selfcheck.notify(problems, "⚠️ cookies 主檔更新後檢查有問題")
        return problems
    except Exception as e:
        log.warning(f"[cookies 監控] 主檔檢查失敗：{e!r}")
        return None


async def check_once(now=None):
    """背景迴圈每分鐘一次：失效中且（主檔有更新 或 距上次試 ≥ PROBE_EVERY）→ 在執行緒池試一次。回傳是否有試"""
    now = time.time() if now is None else now
    sig = _master_signature()
    changed = _master_sig[0] is not None and sig != _master_sig[0]
    _master_sig[0] = sig
    if changed:
        _check_master_after_change()
    if not is_bad():
        return False
    rec = _load()
    if not changed and now - float(rec.get("last_probe") or 0) < PROBE_EVERY:
        if now - float(rec.get("last_alert") or 0) >= REPEAT:
            _mark_bad(rec.get("reason") or "bot_check", rec.get("context") or "持續失效", now)   # 6 小時提醒 / 上次沒送出補送
        return False
    with _lock:
        rec = _load()
        rec["last_probe"] = now
        _save(rec)
    why = "cookies 主檔已更新" if changed else "每 30 分鐘"
    if changed:
        log.info("[cookies 監控] cookies 主檔有更新，馬上檢查是否恢復")
    await asyncio.get_running_loop().run_in_executor(None, _probe_and_update, why)
    return True


async def _loop():
    while True:
        try:
            await asyncio.sleep(CHECK_INTERVAL)
            await check_once()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning(f"[cookies 監控] 檢查失敗：{e!r}")


def start():
    _master_sig[0] = _master_signature()
    first = not _active[0]
    _active[0] = True
    if first and _pending:
        reason, context, confirmed = _pending.pop()
        _handle(reason, f"{context}（啟動時）", confirmed)
    t = _task[0]
    if t is None or t.done():
        _task[0] = asyncio.get_running_loop().create_task(_loop())


def _reset_for_tests():
    with _lock:
        _mem.update(loaded=False, bad=False)
        _recent.clear()
        _probing[0] = False
        _master_sig[0] = None
        _active[0] = False
        _pending.clear()
