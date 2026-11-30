"""更新 yt-dlp 後的「測試解析」（deploy/update-ytdlp.sh 用）：用跟 bot 一樣的選項解析一首歌，
拿得到串流網址 → exit 0；失敗 → exit 1。cookies 走 bot 自己的 ytdl.build_opts（主檔先複製成 0600 暫存檔再給 yt-dlp，
結束時刪掉，主檔不會被 yt-dlp 改寫）。不下載、不連 Discord。

    python deploy/probe-ytdlp.py [網址]
"""
import os
import sys

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)
os.environ.setdefault("DISCORD_TOKEN", "probe-only")      # config 需要有值；這裡不會登入 Discord

DEFAULT_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"    # YouTube 第一支影片（長期存在、19 秒）


def main(argv):
    url = (argv[1] if len(argv) > 1 and argv[1] else os.getenv("MUSICBOT_PROBE_URL") or DEFAULT_URL).strip()
    import yt_dlp
    from musicbot.config import ydl_opts_single
    from musicbot import ytdl
    opts = ytdl.build_opts(dict(ydl_opts_single, quiet=True, no_warnings=True, skip_download=True,
                                socket_timeout=15, retries=1, extractor_retries=1))
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        print(f"[probe] 解析失敗：{str(e)[:300]}")
        return 1
    ok = bool(info and (info.get("url") or info.get("requested_formats")))
    print(f"[probe] {'成功' if ok else '沒有串流網址'}：{(info or {}).get('title', '')[:80]}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
