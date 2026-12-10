"""各伺服器的音量存檔（data/volumes.json）：重啟 / 部署後音量不會掉回預設值。

- 所有改音量的入口（/volume 指令、面板按鈕、網頁 API、Chrome 擴充 API）都走 set_volume()：
  夾在 0～2.0、寫進 state.volumes、同步到正在播的 transformer、排一次延後存檔
- 存檔延後 SAVE_DELAY 秒、連續變更合併成一次（拖滑桿不會一直寫碟）；關機（SIGTERM / atexit）會先 flush()
- 原子寫入（jsonfile.write_atomic）：寫到一半當機也不會留下半個檔
- 讀檔失敗（壞檔 / 格式不對）：原檔改名 volumes.json.corrupt、當作沒存過（用預設音量），不擋啟動
- 讀進來的值一律夾住（非數字 / nan / inf 略過、負值 → 0、超過 2.0 → 2.0）；已經在記憶體裡的值優先（不會被舊檔蓋掉）
- 被踢出伺服器 → forget(gid) 一併從存檔移除。DEFAULT_VOLUME 不變，沒存過的伺服器仍用預設值
"""
import atexit
import json
import math
import os
import threading

from .config import log
from .jsonfile import write_atomic
from .state import state_lock, volumes, volume_transformers

FILE = (os.getenv("MUSICBOT_VOLUME_FILE") or "").strip() or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "volumes.json")
SAVE_DELAY = 1.0            # 秒：連續調整合併成一次寫檔
MAX_VOLUME = 2.0

_lock = threading.Lock()
_timer = [None]
_dirty = [False]
_loaded = [False]


def clamp(v):
    """夾到 0～MAX_VOLUME；不是有限數字 → None"""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return max(0.0, min(MAX_VOLUME, v))


def load():
    """讀存檔進 state.volumes（記憶體裡已有的優先）。回傳讀進幾筆；不會丟例外。"""
    _loaded[0] = True
    try:
        with open(FILE, encoding="utf-8") as f:
            raw = json.load(f)
        vols = raw.get("volumes") if isinstance(raw, dict) else None
        if not isinstance(vols, dict):
            raise ValueError("格式不是 {\"volumes\": {...}}")
    except FileNotFoundError:
        return 0
    except Exception as e:
        log.error(f"[音量] 讀取 volumes.json 失敗（原檔已改名為 volumes.json.corrupt，改用預設音量）：{e!r}")
        try:
            os.replace(FILE, FILE + ".corrupt")
        except OSError:
            pass
        return 0
    n = 0
    with state_lock:
        for k, v in vols.items():
            try:
                gid = int(k)
            except (TypeError, ValueError):
                continue
            vol = clamp(v)
            if gid <= 0 or vol is None:
                continue
            if gid not in volumes:
                volumes[gid] = vol
                n += 1
    if n:
        log.info(f"[音量] 讀回 {n} 個伺服器的音量設定")
    return n


def ensure_loaded():
    """只讀一次（啟動時、或第一次有人調音量前；避免先寫檔把還沒讀進來的舊值蓋掉）"""
    if not _loaded[0]:
        load()


def _write_now():
    with _lock:
        if _timer[0] is not None:
            _timer[0].cancel()
            _timer[0] = None
        if not _dirty[0]:
            return
        _dirty[0] = False
    with state_lock:
        snap = {str(g): round(v, 2) for g, v in volumes.items() if isinstance(g, int) and g > 0}
    try:
        write_atomic(FILE, {"v": 1, "volumes": snap})
    except Exception as e:
        log.warning(f"[音量] 寫入 volumes.json 失敗（下次調整會再試）：{e!r}")
        _dirty[0] = True


def flush():
    """把還沒寫進檔案的音量立刻寫入（關機時、測試用）"""
    _write_now()


def save_soon():
    with _lock:
        _dirty[0] = True
        if _timer[0] is not None:
            return
        t = threading.Timer(SAVE_DELAY, _write_now)
        t.daemon = True
        _timer[0] = t
        t.start()


atexit.register(flush)


def set_volume(gid, vol):
    """唯一的改音量入口。vol = 0～2.0 的比例（1.0 = 100%）。回傳實際生效（夾過）的值；vol 不是有限數字 → ValueError"""
    v = clamp(vol)
    if v is None:
        raise ValueError("音量不是有限數字")
    ensure_loaded()
    with state_lock:
        volumes[gid] = v
        tr = volume_transformers.get(gid)
        if tr is not None:
            try:
                tr.volume = v
            except Exception:
                pass
    save_soon()
    return v


def forget(gid):
    """伺服器被移除：從記憶體與存檔拿掉"""
    ensure_loaded()
    with state_lock:
        had = volumes.pop(gid, None) is not None
    if had:
        save_soon()
