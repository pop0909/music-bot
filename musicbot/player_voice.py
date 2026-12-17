"""語音連線（加入 / 停止 / 離開）、Discord 互動回覆、點歌解析。從 player.py 拆出，行為不變。

留在 player.py 的函式與測試會替換的名字（player.X）一律經 `_p.X` 在呼叫時取用：
測試 mock.patch.object(player, ...) 照樣生效，也避免循環 import（_p 在檔案最後才 import）。
"""
import asyncio
from functools import partial

import yt_dlp

from .config import log, ydl_opts
from .state import (
    queues, voice_clients, current_voice_channel, note_song_meta, notify_change, idle_leave_tasks,
)
from .utils import clean_str
from . import audio, ytdl


# 刻意斷線（/leave、休眠、重連前清殘留連線）的時間：之後幾秒內收到「bot 離開語音」事件就不當成被踢
_deliberate = {}         # gid: time.monotonic()
DELIBERATE_WINDOW = 10.0
KICK_RECHECK = 1.5       # 收到 bot 離開語音的事件後等一下再確認（discord.py 自己重連 / 換區時會短暫斷開）


def mark_deliberate(gid):
    import time
    _deliberate[gid] = time.monotonic()


def _was_deliberate(gid):
    import time
    t = _deliberate.get(gid)
    return t is not None and time.monotonic() - t < DELIBERATE_WINDOW


# 每個伺服器一把語音鎖：加入 / 切換 / 離開 / 清殘留 / 被踢處理一次只做一個。
# 2026-12-17 19:15–19:18：網頁逾時回「處理中」後使用者重按、自動重連、恢復佇列同時進來，
# 好幾組 channel.connect() 互搶；舊的那組 15 秒逾時收尾時 discord.py 會對整個伺服器送「離開語音」，
# 錯誤處理又拆掉「當下」登記的 guild.voice_client，把後來剛連上、正在播歌的新連線一起踢掉。
_voice_locks = {}        # gid: (event loop, asyncio.Lock)


def _voice_lock(gid):
    """這個伺服器的語音鎖。在目前執行中的事件迴圈上建立 / 取用：
    網頁請求經 webcore.run_async 一律排到 Discord 事件迴圈上執行，所以跟 Discord 指令、休眠檢查共用同一把鎖；
    測試每次 asyncio.run 是新的迴圈 → 換新鎖，不會拿到綁在舊迴圈上的鎖。"""
    loop = asyncio.get_running_loop()
    ent = _voice_locks.get(gid)
    if ent is None or ent[0] is not loop:
        ent = (loop, asyncio.Lock())
        _voice_locks[gid] = ent
    return ent[1]


def _may_touch_guild(vc):
    """拆 vc 時可不可以對伺服器送「離開語音」並 cleanup()。
    只有 guild 目前登記的是「別的」VoiceClient 時才不行：cleanup() 會把 guild 目前登記的那個移除，
    disconnect 會對整個伺服器送離開語音，兩者都會拆掉後來換上的新連線。
    guild 沒登記任何連線（None）或就是 vc 本身 → 可以（跟舊行為一樣）。"""
    try:
        guild = getattr(vc, "guild", None)
    except Exception:
        guild = None
    if guild is None:
        return True
    cur = getattr(guild, "voice_client", None)
    return cur is None or cur is vc


def _connected(vc):
    try:
        return bool(vc) and vc.is_connected()
    except Exception:
        return False


def _stop_background(vc):
    """停掉這個 VoiceClient 自己的 discord.py 背景任務（握手 _connector、斷線自動重連 _runner），
    並關掉它的自動重連，丟棄後不會偷偷再連回來跟新連線互搶。只用防禦性 getattr，相容不同版本。"""
    conn = getattr(vc, "_connection", None)
    if conn is None:
        return
    try:
        conn.reconnect = False
    except Exception:
        pass
    for name in ("_connector", "_runner"):
        task = getattr(conn, name, None)
        if task is None:
            continue
        try:
            if not task.done():
                task.cancel()
        except Exception:
            pass
        try:
            setattr(conn, name, None)
        except Exception:
            pass


async def _close_detached(vc):
    """已經不在 guild 登記上的舊 VoiceClient：只收掉它自己的資源，不對伺服器送「離開語音」、不動登記"""
    conn = getattr(vc, "_connection", None)
    try:
        vc.stop()
    except Exception:
        pass
    if conn is None:
        return
    ws = getattr(conn, "ws", None)
    close = getattr(ws, "close", None)
    if callable(close):
        try:
            res = close()
            if asyncio.iscoroutine(res):
                await asyncio.wait_for(res, 5)
        except Exception:
            pass
    for name in ("pause", "stop"):
        fn = getattr(getattr(conn, "_socket_reader", None), name, None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass
    sock = getattr(conn, "socket", None)
    if sock is not None:
        try:
            sock.close()
        except Exception:
            pass


async def on_self_voice_update(guild, before, after):
    """bot 自己的語音狀態變了：被管理員斷線 / 踢出 → 清掉播放狀態、記下佇列；被移到別的頻道 → 更新記錄的頻道"""
    gid = guild.id
    b = before.channel.id if before.channel else None
    a = after.channel.id if after.channel else None
    if a is not None:
        if a != b:
            current_voice_channel[gid] = {"id": after.channel.id, "name": after.channel.name}
            log.info(f"[語音] {gid} bot 被移到「{after.channel.name}」")
            notify_change()
        return
    if b is None or _was_deliberate(gid):
        return
    await asyncio.sleep(KICK_RECHECK)
    vc = guild.voice_client
    if _connected(vc) or _was_deliberate(gid):
        return                       # 已經重新連上（discord.py 自動重連）或期間有人叫 bot 加入 / 離開
    if _voice_lock(gid).locked():
        return                       # 正在加入 / 離開語音：這次斷線多半是那次操作自己造成的，交給它處理
    async with _voice_lock(gid):
        vc = guild.voice_client
        if _connected(vc) or _was_deliberate(gid):
            return                   # 等鎖期間已經重新連上
        from . import idlesleep
        n = idlesleep.remember_queue(gid, force_current=True)
        idlesleep.clear_session(gid)     # 被踢 = 不要在重啟後自己跑回去
        mark_deliberate(gid)
        await _p._clear_guild_state(gid)
        if vc:
            await _force_cleanup_vc(vc)
        if voice_clients.get(gid) is vc or not _connected(voice_clients.get(gid)):
            voice_clients.pop(gid, None)
    log.info(f"[語音] {gid} bot 被移出語音頻道，已停止播放（保留 {n} 首，可在網頁繼續播放）")
    try:
        await _p._update_panel(gid, "🔌 已被移出語音頻道，播放已停止。點歌或 /join 就會回來"
                               + ("，網頁面板可繼續上次的佇列" if n else ""), view=None, remove=True)
    except Exception:
        pass
    notify_change()


async def _force_cleanup_vc(vc):
    """強制拆掉一個 VoiceClient（殘留的已斷線連線、離開語音、失敗的連線嘗試）。

    只處理傳進來的這一個：
    - 先停掉它自己的背景任務（握手、斷線自動重連），丟棄後不會自己連回來。
    - 它仍是 guild 目前登記的連線 → 照舊 disconnect(force=True)（對伺服器送離開語音）+ cleanup()。
    - 它已經不是目前登記的連線（guild 上已經換成別的、或較新的連線）→ 絕不呼叫 cleanup()
      （會把 guild 目前登記的那個移除）或 disconnect（對整個伺服器送離開語音），只收掉它自己的資源。
    """
    if not vc:
        return
    _stop_background(vc)
    if not _may_touch_guild(vc):
        await _close_detached(vc)
        return
    try:
        mark_deliberate(vc.guild.id)
    except Exception:
        pass
    try:
        await vc.disconnect(force=True)
    except Exception:
        pass
    _stop_background(vc)
    if _may_touch_guild(vc):             # disconnect 途中被換成別的連線 → 不再 cleanup，免得移除新的
        try:
            vc.cleanup()
        except Exception:
            pass


async def _drop_attempt(guild, vc):
    """丟掉一次失敗的連線嘗試自己建立的 vc（vc=None 表示這次嘗試沒有建立任何東西 → 不動別人的連線）"""
    if vc is None:
        return
    await _force_cleanup_vc(vc)
    if voice_clients.get(guild.id) is vc:
        voice_clients.pop(guild.id, None)


async def connect_voice(guild, channel, attempts=3):
    """加入 / 切換語音頻道，處理殘留的 VoiceClient 並重試。回傳 VoiceClient，失敗丟出最後的例外。

    重連失敗的原因：停止 / 離開 / 網路斷線後，guild.voice_client 有時還留著一個「已斷線」的 VoiceClient
    （或 voice_clients[gid] 存著舊物件）。舊邏輯看到它存在就對它 move_to()，或直接 channel.connect()
    → discord.py 回「Already connected to a voice channel」或逾時，bot 就再也進不了語音。

    同一個伺服器同時只跑一個加入 / 離開流程（_voice_lock）：拿到鎖後先重看一次，已經連上就直接用
    （或切換頻道），不會再開一組握手。
    """
    gid = guild.id
    from . import idlesleep
    idlesleep.wake(gid, "加入語音")
    task = idle_leave_tasks.pop(gid, None)      # 剛加入就取消舊的「閒置自動離開」計時，避免它把新連線踢掉
    if task and not task.done():
        task.cancel()
    async with _voice_lock(gid):
        return await _connect_voice_locked(guild, channel, attempts)


async def _connect_voice_locked(guild, channel, attempts):
    gid = guild.id
    last = None
    for i in range(attempts):
        vc = guild.voice_client
        mine = None                              # 這次嘗試自己建立、而且還沒成功的 VoiceClient
        try:
            if _connected(vc):
                if vc.channel and vc.channel.id != channel.id:
                    await vc.move_to(channel)
            else:
                if vc:
                    log.info(f"[語音] {gid} 清掉殘留的語音連線後重新加入")
                    await _force_cleanup_vc(vc)
                stale = voice_clients.get(gid)
                if stale is not None and stale is not vc:
                    voice_clients.pop(gid, None)
                    if not _connected(stale):    # 還連著的不拆（可能是剛接回來的連線）
                        await _force_cleanup_vc(stale)
                before = guild.voice_client
                # reconnect=True 維持不變：這個參數也決定連上之後斷線時 discord.py 會不會自己重連
                # （_poll_voice_ws），設 False 會讓聽歌中途短暫斷網時不再自動恢復。
                # 被丟棄的舊連線改由 _stop_background() 停掉背景任務、關掉它的 reconnect。
                try:
                    vc = await channel.connect(timeout=15, reconnect=True)
                except BaseException:
                    cur = guild.voice_client
                    if cur is not None and cur is not before and not _connected(cur):
                        mine = cur               # channel.connect 失敗時不回傳它建立的物件，從登記上認出；已連上的是別人的新連線
                    raise
                mine = vc
            voice_clients[gid] = vc
            current_voice_channel[gid] = {"id": channel.id, "name": channel.name}
            notify_change()
            return vc
        except asyncio.CancelledError:
            # 被取消的任務裡再 await 會立刻又收到 CancelledError → 用 shield 讓清理做完
            try:
                await asyncio.shield(_drop_attempt(guild, mine))
            except BaseException:
                pass
            raise
        except Exception as e:
            last = e
            log.warning(f"[語音] 加入 {channel.name} 失敗（第 {i + 1} 次）：{e!r}")
            await _drop_attempt(guild, mine)     # 只拆自己這次建立的；別人的（或原本就連著的）不動
            if mine is None:
                cur = guild.voice_client
                if cur is not None and not _connected(cur):
                    await _force_cleanup_vc(cur)  # 沒建立新物件（例如 Already connected）：只清已斷線的殘留
            if not _connected(voice_clients.get(gid)):
                voice_clients.pop(gid, None)
            if i + 1 < attempts:
                await asyncio.sleep(1 + i)
    raise last


async def stop_playback(gid, vc=None, guild=None):
    """停止：淡出 → 清空佇列與播放狀態 → 停掉目前歌曲，但「留在語音頻道」"""
    if vc is None and guild is not None:
        vc = guild.voice_client
    if vc is None:
        vc = voice_clients.get(gid)
    if vc and vc.is_connected():
        try:
            await audio.fade_out_stop(gid, vc, stop=False)   # 只淡出；先清狀態再 stop，after_play 才不會接著播
        except Exception:
            pass
    await _p._clear_guild_state(gid)
    from .state import user_stopped
    user_stopped[gid] = True             # 接下來 after_play → play_next 不補推薦歌（停止 = 真的停）
    if vc:
        try:
            vc.stop()
        except Exception:
            pass
        if vc.is_connected():
            voice_clients[gid] = vc          # 仍在語音中，保留連線紀錄
    await _p._update_panel(gid, "⏹ 已停止播放（佇列已清空）", view=None, remove=True)


async def leave_voice(gid, guild):
    """離開語音頻道（/leave）：清狀態 + 強制斷線，確保之後一定能重新加入。
    跟加入語音共用同一把伺服器語音鎖：不會在別人連到一半時把它拆掉，也不會拆到後來換上的新連線。"""
    mark_deliberate(gid)
    try:
        from . import idlesleep
        idlesleep.clear_session(gid)    # 刻意離開：重啟後不自動回去
    except Exception:
        pass
    async with _voice_lock(gid):
        vc = guild.voice_client or voice_clients.get(gid)
        if vc and vc.is_connected():
            try:
                await audio.fade_out_stop(gid, vc, stop=False)
            except Exception:
                pass
        await _p._clear_guild_state(gid)
        task = idle_leave_tasks.pop(gid, None)
        if task and not task.done():
            task.cancel()
        if vc:
            try:
                vc.stop()
            except Exception:
                pass
            await _force_cleanup_vc(vc)
        stored = voice_clients.pop(gid, None)
        if stored is not None and stored is not vc and not _connected(stored):
            await _force_cleanup_vc(stored)
    return bool(vc)


async def reply(interaction, content, **kw):
    """已 defer / 已回應過就改用 followup，避免 InteractionResponded。"""
    kw.setdefault("ephemeral", True)
    try:
        if interaction.response.is_done():
            await interaction.followup.send(content, **kw)
        else:
            await interaction.response.send_message(content, **kw)
    except Exception as e:
        log.warning(f"[互動] 回覆失敗：{e!r}")


async def get_voice_client(interaction):
    if not interaction.user.voice or not interaction.user.voice.channel:
        await reply(interaction, "請先加入語音頻道")
        return None
    channel = interaction.user.voice.channel
    cur = interaction.guild.voice_client
    from .discord_ux import voice_precheck, voice_error_text
    if not (cur and cur.is_connected() and cur.channel == channel):
        problem = voice_precheck(interaction.guild, channel)   # 沒權限 / 頻道滿了：直接說原因，不要等 3 次重試逾時
        if problem:
            await reply(interaction, problem)
            return None
    # 需要實際連線 / 移動時先 defer：connect_voice 可能花上數十秒，互動 token 3 秒就過期
    if not (cur and cur.is_connected() and cur.channel == channel) and not interaction.response.is_done():
        try:
            await interaction.response.defer(thinking=True, ephemeral=True)
        except Exception as e:
            log.warning(f"[互動] defer 失敗：{e!r}")
    try:
        return await _p.connect_voice(interaction.guild, channel)
    except Exception as e:
        log.error(f"[語音] 無法加入：{e!r}")
        await reply(interaction, voice_error_text(e, channel))   # 舊版直接顯示例外原文（常常是空的或英文）
        return None


def _search_entries(info):
    """yt-dlp 文字搜尋的結果 → 只留可以暫存的欄位（扁平結果，沒有會過期的串流網址）；不是搜尋結果回傳 None"""
    if not info or info.get("extractor_key") != "YoutubeSearch":
        return None
    out = []
    for e in ytdl.video_entries(info):
        out.append({"id": e["id"], "url": e.get("webpage_url") or e.get("url") or f"https://www.youtube.com/watch?v={e['id']}",
                    "title": e.get("title") or "未知", "duration": e.get("duration") or 0})
    return out


def _play_source(source):
    """/play 可選「來源」參數：只接受 youtube / bilibili，其他或沒填都當 YouTube。"""
    s = getattr(source, "value", source)
    s = (str(s) if s is not None else "").strip().lower()
    return "bilibili" if s == "bilibili" else "youtube"


def _bili_search_entries(rows):
    """B 站搜尋列 → 跟 YouTube 文字搜尋一樣的扁平 entries（只取第一首）。"""
    out = []
    for r in rows or []:
        url = (r.get("url") or "").strip()
        if not url:
            continue
        out.append({
            "id": url, "url": url, "webpage_url": url,
            "title": r.get("title") or "未知", "duration": r.get("duration") or 0,
        })
        break
    return out


async def _lookup_bili_keyword(query):
    from . import searchcache, bilibili
    hit = searchcache.get("play1bili", query)
    if hit:
        log.info(f"[搜尋暫存] 命中 /play B 站：{query[:80]}")
        return {"entries": hit}
    loop = asyncio.get_running_loop()
    rows = await loop.run_in_executor(None, lambda: bilibili.search(query, 1))
    entries = _bili_search_entries(rows)
    if not entries:
        return None
    searchcache.put("play1bili", query, entries)
    return {"entries": entries}


async def _lookup(query, source="youtube"):
    """/play 的查詢：打字搜尋先看暫存（searchcache），貼網址照常每次解析（不理來源）。
    關鍵字預設搜 YouTube，來源選 Bilibili 時改走 B 站公開搜尋。
    打字搜尋只取第一首「影片」：YouTube 有時把頻道 / 播放清單排在第一筆（例如「tuki.」→ 頻道 tuki.(17)），
    以前用 default_search 的 ytsearch1 會把頻道網址塞進隊列、播不出來。"""
    from . import searchcache, bilibili
    if searchcache.is_url(query) and bilibili.is_page(query):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, bilibili.lookup_ytdl_shape, query)
    cacheable = not searchcache.is_url(query)
    if cacheable and _play_source(source) == "bilibili":
        return await _lookup_bili_keyword(query)
    if cacheable:
        hit = searchcache.get("play1v", query)
        if hit:
            log.info(f"[搜尋暫存] 命中 /play：{query[:80]}")
            return {"entries": hit}
    loop = asyncio.get_running_loop()
    q = f"ytsearch3:{query}" if cacheable else query
    with yt_dlp.YoutubeDL(ytdl.build_opts(ydl_opts)) as ydl:
        info = await loop.run_in_executor(None, partial(ydl.extract_info, q, download=False))
    if not cacheable:
        return info
    entries = _search_entries(info)
    if entries is None:          # 不是 YouTube 搜尋結果（不會發生，保險）：照原樣
        return info
    entries = entries[:1]
    searchcache.put("play1v", query, entries)
    return {"entries": entries} if entries else None


async def _process_and_play(interaction, query, gid, vc, source="youtube"):
    if not interaction.response.is_done():
        await interaction.response.defer(thinking=True, ephemeral=True)
    from . import searchcache
    from .utils import song_host_allowed, URL_NOT_ALLOWED, SEARCH_QUERY_MAX, SEARCH_QUERY_TOO_LONG
    if searchcache.is_url(query) and not song_host_allowed(query):
        await interaction.followup.send(f"⚠️ {URL_NOT_ALLOWED}（其他網址不能點歌；也可以直接打歌名搜尋）", ephemeral=True)
        return
    if not searchcache.is_url(query) and len(query) > SEARCH_QUERY_MAX:
        await interaction.followup.send(f"⚠️ {SEARCH_QUERY_TOO_LONG}", ephemeral=True)
        return
    try:
        info = await _lookup(query, source)
        if not info:
            await interaction.followup.send("找不到歌曲，換個關鍵字試試", ephemeral=True)
            return
        from .state import queue_room, queue_full_message
        added = full_skipped = 0
        added_songs = []
        entries = info.get("entries", [info])
        for entry in entries:
            if entry:
                url = entry.get("webpage_url") or entry.get("url")
                if url and not url.startswith("http"):
                    url = f"https://www.youtube.com/watch?v={entry['id']}"
                if url:
                    if queue_room(gid) <= 0:
                        full_skipped += 1
                        continue
                    title = clean_str(entry.get("title", "未知"))[:200]
                    queues[gid].append((url, title))
                    note_song_meta(gid, url, requester=interaction.user.display_name, source="user")
                    added_songs.append((url, title))
                    added += 1
        if added == 0:
            msg = f"⚠️ {queue_full_message()}" if full_skipped else "讀不到這首歌，請換個網址或關鍵字"
            await interaction.followup.send(msg, ephemeral=True)
            return
        from . import actionlog       # 操作紀錄：一首記歌名；YouTube 播放清單只記一筆「N 首」
        actionlog.record_add(gid, actionlog.discord_actor(interaction), added_songs,
                             label=(f"清單：{clean_str(info.get('title') or '')[:80]}" if len(added_songs) > 1 and info.get("title") else None))
        from .discord_ux import md, announce
        idle = not vc.is_playing() and not vc.is_paused()
        extra = f"（佇列已滿，另有 {full_skipped} 首沒加入）" if full_skipped else ""
        who = md(interaction.user.display_name)
        if added == 1:
            # 打關鍵字時使用者不知道挑到哪一首 → 回覆要寫出歌名與位置（跟網頁「已加入，排在第 N 首」一致）
            t = md(added_songs[0][1], 150)
            pos = len(queues[gid])
            mine = f"▶ 馬上播放：**{t}**" if idle and pos == 1 else f"✅ 已加入佇列第 {pos} 首：**{t}**"
            public = f"🎵 **{who}** 點了 **{t}**"
        else:
            mine = f"✅ 已將 **{added}** 首歌加入佇列{extra}"
            public = f"🎵 **{who}** 加入了 **{added}** 首歌"
        if idle:
            from . import prewarm
            prewarm.arm_upcoming(gid, added_songs[0][0])
        await interaction.followup.send(mine, ephemeral=True)
        await announce(gid, public)
        if idle:
            await _p.play_next(gid)
    except Exception as e:
        log.error(f"_process Error: {e}")
        await interaction.followup.send(f"⚠️ 點歌失敗：{ytdl.friendly_error(e, '點歌解析')}", ephemeral=True)


from . import player as _p  # noqa: E402  放最後：player 載入完才取用（見上方說明）
