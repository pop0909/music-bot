"""JSON 檔原子寫入（全專案共用）：先寫同資料夾的暫存檔、fsync，再 os.replace，
寫到一半當機 / 斷電也不會把原檔清空或留下半個檔。暫存檔名每次不同（pid + 執行緒 + 亂數），
兩個執行緒同時寫同一個檔也不會互相蓋掉對方寫到一半的暫存檔。"""
import json
import os
import tempfile


def _fsync_dir(d):
    if os.name != "posix":
        return
    try:
        fd = os.open(d, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_atomic(path, obj, private=False, indent=None):
    """寫入 path。private=True → 檔案權限 0600（含金鑰雜湊 / 登入紀錄等）。indent=None → 最精簡格式。
    失敗會丟例外（呼叫端決定要不要吞掉），暫存檔一定會清掉。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            if indent is None:
                json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
            else:
                json.dump(obj, f, ensure_ascii=False, indent=indent)
            f.flush()
            os.fsync(f.fileno())
        # mkstemp 一律 0600；一般檔案放寬成 0644（跟舊版一樣）
        try:
            os.chmod(tmp, 0o600 if private else 0o644)
        except OSError:
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(d)
