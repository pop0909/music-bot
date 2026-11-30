"""網頁 API：YouTube cookies 狀態與上傳（只有擁有者；webauth.OWNER_ONLY 擋掉其他人，POST 也要同源）

GET  /api/cookies          主檔狀態（時間 / 大小 / 有沒有 LOGIN_INFO / 到期 / 失效監控 / 每日檢查 / 上傳進度），不含任何 cookie 值
POST /api/cookies          上傳：multipart 的 file，或 JSON / 表單的 text（貼上）；force=1 → 缺 LOGIN_INFO 或測試沒過也換上
由 webapi.py 最後載入。
"""
from flask import request, jsonify

from .webapi import flask_app
from . import cookieupload


@flask_app.route("/api/cookies")
def api_cookies_status():
    return jsonify(cookieupload.status())


def _truthy(v):
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


@flask_app.route("/api/cookies", methods=["POST"])
def api_cookies_upload():
    limit = cookieupload.MAX_BYTES
    if request.content_length is not None and request.content_length > limit + 64 * 1024:
        return jsonify({"status": "error", "code": "too_large", "message": f"檔案太大（上限 {limit // 1024} KB）"}), 413
    raw = None
    force = False
    f = request.files.get("file")
    if f is not None:
        raw = f.stream.read(limit + 1)
        force = _truthy(request.form.get("force"))
    else:
        data = request.get_json(silent=True)
        if isinstance(data, dict):
            raw = data.get("text")
            force = _truthy(data.get("force"))
        elif request.form.get("text") is not None:
            raw = request.form.get("text")
            force = _truthy(request.form.get("force"))
    if raw is None or (isinstance(raw, (str, bytes)) and not raw):
        return jsonify({"status": "error", "code": "empty", "message": "沒有收到檔案或內容"}), 400
    if not isinstance(raw, (str, bytes)):
        return jsonify({"status": "error", "code": "invalid", "message": "格式不對"}), 400
    code, body = cookieupload.start(raw, force=force)
    return jsonify(body), code
