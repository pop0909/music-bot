"""
🎵 Music Bot V6 — 入口
啟動順序：載入歌單 → 背景執行緒跑 Flask → 主執行緒跑 Discord bot

模組結構：
  musicbot/config.py   設定（logging、env、yt-dlp）
  musicbot/state.py    所有 guild 狀態 + 全域鎖
  musicbot/utils.py    clean_str / format_time
  musicbot/storage.py  list.txt 歌單
  musicbot/bot.py      Discord client 與事件
  musicbot/views.py    按鈕面板與 Modal
  musicbot/player.py   播放引擎核心
  musicbot/commands.py slash 指令
  musicbot/webcore.py  Web 控制輔助函數
  musicbot/webapi.py   Flask API + SSE
"""
import threading

# 記憶體：一開始就限制 glibc malloc arena 數量（要在開任何執行緒之前；Windows / macOS 自動略過），見 musicbot/memtrim.py
from musicbot import memtrim as _memtrim
_ARENA_MAX = _memtrim.configure()

# 先 import bot（建立 client），再 import commands（註冊 slash 指令）
from musicbot.bot import run as run_bot, client
from musicbot import commands as _commands  # noqa: F401 — 觸發指令註冊
from musicbot.config import log
from musicbot.storage import load_local_playlist
from musicbot.webapi import start_flask


if __name__ == "__main__":
    log.info("=" * 30)
    log.info("Music Bot V6 啟動中...")
    log.info("=" * 30)
    if _ARENA_MAX:
        log.info(f"[記憶體] malloc arena 上限 {_ARENA_MAX}（閒置時會把用不到的記憶體還給系統）")

    # 載入歌單
    load_local_playlist()
    # 操作紀錄：啟動時清掉超過 7 天的
    from musicbot import actionlog
    actionlog.prune()

    # 各伺服器上次的音量（data/volumes.json）：要在網頁伺服器 / Discord 之前讀進來，面板才不會先顯示預設值
    from musicbot import volstore
    volstore.load()

    # 啟動 Flask 網頁伺服器（背景執行緒）
    flask_thread = threading.Thread(target=start_flask, daemon=True)
    flask_thread.start()

    # 啟動 Discord 機器人（主執行緒，封鎖）
    log.info("[Discord] 正在連線...")
    from musicbot import alerts
    alerts.mark_started()

    import signal
    def _on_term(signum, frame):
        # systemctl stop / restart：視為正常關閉；先記下語音頻道與佇列，重啟後自動接回
        try:
            from musicbot import idlesleep
            idlesleep.save_session()
        except Exception:
            pass
        try:
            from musicbot import actionlog
            actionlog.flush()       # 延後寫檔的操作紀錄先寫進去
        except Exception:
            pass
        try:
            from musicbot import volstore
            volstore.flush()        # 1 秒內剛調的音量也先存起來
        except Exception:
            pass
        alerts.mark_stopped()
        raise KeyboardInterrupt
    try:
        signal.signal(signal.SIGTERM, _on_term)
    except (ValueError, AttributeError):
        pass
    from musicbot import sdnotify

    def _loop():
        return getattr(client, "loop", None)      # 還沒開始連線時 discord.py 會丟例外 → 當成還在啟動
    sdnotify.start(_loop)            # 只在 systemd 有設 WatchdogSec 時才會動
    try:
        run_bot()
    except (KeyboardInterrupt, SystemExit):
        alerts.mark_stopped()
        raise
    except BaseException as e:
        log.critical(f"[主程式] 當機：{e!r}", exc_info=True)
        alerts.mark_stopped(f"{type(e).__name__}: {e}")
        raise
    else:
        alerts.mark_stopped()
