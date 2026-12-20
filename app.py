import json
import os
import re
import threading
import uuid
from flask import Flask, jsonify, render_template, request, send_from_directory
import yt_dlp

app = Flask(__name__)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.getenv("CONFIG_FILE", os.path.join("/tmp", "pvd_config.json"))
COOKIES_FILE = os.getenv("YTDLP_COOKIES_FILE", "/etc/secrets/cookies.txt").strip()
tasks = {}
lock = threading.Lock()


def resolve_base_folder():
    env_base = (os.getenv("BASE_DOWNLOAD_DIR") or "").strip()
    if env_base and not env_base.startswith("/sdcard"):
        return env_base
    return os.path.join("/tmp", "pvd_downloads")


BASE = resolve_base_folder()
DEFAULT_FOLDER = os.path.join(BASE, "Download")


def safe_path(path):
    if not path:
        return False
    base = os.path.realpath(BASE)
    target = os.path.realpath(path)
    return target == base or target.startswith(base + os.sep)


def load_folder():
    os.makedirs(DEFAULT_FOLDER, exist_ok=True)
    folder = DEFAULT_FOLDER
    try:
        with open(CONFIG, "r", encoding="utf-8") as f:
            candidate = json.load(f).get("download_folder", DEFAULT_FOLDER)
        if candidate and not str(candidate).startswith("/sdcard") and safe_path(candidate):
            os.makedirs(candidate, exist_ok=True)
            folder = os.path.realpath(candidate)
    except (OSError, ValueError, TypeError):
        pass
    return folder


DOWNLOAD_FOLDER = load_folder()


def get_cookiefile_if_valid():
    if COOKIES_FILE and os.path.isfile(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0:
        return COOKIES_FILE
    return None


@app.route("/")
def index():
    return render_template("index.html")


def valid_youtube_url(url):
    return bool(re.match(r"^https?://(www\.)?(youtube\.com|youtu\.be)/", url, re.I))


@app.post("/api/search")
def search():
    data = request.get_json(silent=True) or {}
    query = str(data.get("query", "")).strip()
    page = max(1, min(int(data.get("page", 1)), 100))
    if not query:
        return jsonify(error="সার্চ লিখুন অথবা YouTube লিংক দিন"), 400

    if valid_youtube_url(query):
        target = query
        page = 1
    else:
        target = f"ytsearch{page * 10}:" + query

    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist"}
    cookiefile = get_cookiefile_if_valid()
    if cookiefile:
        opts["cookiefile"] = cookiefile

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(target, download=False)
        entries = info.get("entries") if info and info.get("entries") else [info]
        entries = [e for e in (entries or []) if e]
        if not valid_youtube_url(query):
            entries = entries[(page - 1) * 10 : page * 10]

        results = []
        for item in entries:
            vid = item.get("id")
            webpage = item.get("webpage_url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
            if not webpage:
                continue
            results.append({
                "id": vid or "",
                "title": item.get("title") or "Untitled",
                "thumbnail": item.get("thumbnail") or (f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else ""),
                "duration": item.get("duration_string") or "ভিডিও",
                "uploader": item.get("uploader") or item.get("channel") or "YouTube",
                "url": webpage,
            })
        return jsonify(results=results, has_more=(len(results) == 10 and not valid_youtube_url(query)), page=page)
    except Exception as e:
        return jsonify(error=str(e)[:300]), 500


def progress_hook(task_id):
    def hook(d):
        with lock:
            t = tasks.get(task_id)
            if not t:
                return
            if d.get("status") == "downloading":
                done = d.get("downloaded_bytes") or 0
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                speed = d.get("speed") or 0
                t.update({
                    "status": "downloading",
                    "percent": round(done * 100 / total, 1) if total else 0,
                    "downloaded_text": f"{done / 1048576:.2f} MB" + (f" / {total / 1048576:.2f} MB" if total else ""),
                    "speed_text": f"{speed / 1024:.1f} KB/s" if speed else "গতি হিসাব হচ্ছে...",
                })
            elif d.get("status") == "finished":
                t.update(status="processing", percent=100, speed_text="ফাইল প্রসেস হচ্ছে...")
    return hook


def download_worker(task_id, url, quality, folder):
    try:
        os.makedirs(folder, exist_ok=True)
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "progress_hooks": [progress_hook(task_id)],
            "outtmpl": os.path.join(folder, "%(title).150B.%(ext)s"),
            "windowsfilenames": True,
        }
        cookiefile = get_cookiefile_if_valid()
        if cookiefile:
            opts["cookiefile"] = cookiefile

        if quality == "mp3":
            opts.update({
                "format": "bestaudio/best",
                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }],
            })
        else:
            h = int(quality)
            opts.update({
                "format": f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best",
                "merge_output_format": "mp4",
            })

        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        with lock:
            tasks[task_id].update(status="completed", percent=100, speed_text="ডাউনলোড সম্পন্ন")
    except Exception as e:
        with lock:
            tasks[task_id].update(status="error", speed_text=str(e)[:250])


@app.post("/api/download/start")
def start_download():
    data = request.get_json(silent=True) or {}
    url = str(data.get("url", "")).strip()
    quality = str(data.get("quality", "720"))
    if not valid_youtube_url(url):
        return jsonify(error="সঠিক YouTube URL পাওয়া যায়নি"), 400
    if quality not in {"mp3", "360", "720", "1080", "2160"}:
        return jsonify(error="Quality সঠিক নয়"), 400
    task_id = uuid.uuid4().hex[:10]
    with lock:
        tasks[task_id] = {
            "id": task_id,
            "title": str(data.get("title", "Video"))[:200],
            "thumbnail": str(data.get("thumbnail", ""))[:1000],
            "quality": quality.upper(),
            "status": "starting",
            "percent": 0,
            "downloaded_text": "0 MB",
            "speed_text": "শুরু হচ্ছে...",
        }
    threading.Thread(target=download_worker, args=(task_id, url, quality, DOWNLOAD_FOLDER), daemon=True).start()
    return jsonify(task_id=task_id)


@app.get("/api/download/status/<task_id>")
def download_status(task_id):
    with lock:
        item = tasks.get(task_id)
        if not item:
            return jsonify(error="Task পাওয়া যায়নি"), 404
        return jsonify(item.copy())


@app.get("/api/folder")
def browse_folder():
    current = request.args.get("path", DOWNLOAD_FOLDER)
    if not safe_path(current) or not os.path.isdir(current):
        current = DOWNLOAD_FOLDER
    current = os.path.realpath(current)
    root = os.path.realpath(BASE)
    folders = []
    try:
        for name in sorted(os.listdir(current), key=str.lower):
            full = os.path.join(current, name)
            if not name.startswith(".") and os.path.isdir(full) and safe_path(full):
                folders.append({"name": name, "path": full})
    except PermissionError:
        pass
    return jsonify(
        active_folder=DOWNLOAD_FOLDER,
        current_path=current,
        parent_path=os.path.dirname(current) if current != root else None,
        subfolders=folders,
    )


@app.post("/api/folder/create")
def create_folder():
    data = request.get_json(silent=True) or {}
    parent, name = data.get("path", ""), str(data.get("name", "")).strip()
    if not safe_path(parent) or not os.path.isdir(parent):
        return jsonify(error="Parent folder সঠিক নয়"), 400
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        return jsonify(error="Folder name সঠিক নয়"), 400
    target = os.path.join(parent, name)
    if not safe_path(target):
        return jsonify(error="Path অনুমোদিত নয়"), 400
    try:
        os.makedirs(target, exist_ok=True)
        return jsonify(path=os.path.realpath(target))
    except OSError as e:
        return jsonify(error=str(e)), 500


@app.post("/api/folder/set")
def set_folder():
    global DOWNLOAD_FOLDER
    data = request.get_json(silent=True) or {}
    path = data.get("path", "")
    if not safe_path(path):
        return jsonify(error="Folder path সঠিক নয়"), 400
    try:
        os.makedirs(path, exist_ok=True)
        DOWNLOAD_FOLDER = os.path.realpath(path)
        os.makedirs(os.path.dirname(CONFIG) or ".", exist_ok=True)
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump({"download_folder": DOWNLOAD_FOLDER}, f, ensure_ascii=False, indent=2)
        return jsonify(status="saved", active_folder=DOWNLOAD_FOLDER)
    except OSError as e:
        return jsonify(error=str(e)), 500


@app.get("/api/files")
def list_files():
    items = []
    try:
        for name in sorted(os.listdir(DOWNLOAD_FOLDER), reverse=True):
            path = os.path.join(DOWNLOAD_FOLDER, name)
            ext = os.path.splitext(name)[1].lower()
            if os.path.isfile(path) and ext in {".mp4", ".mp3", ".m4a", ".webm", ".opus"} and not name.endswith(".part"):
                items.append({
                    "name": name,
                    "size": f"{os.path.getsize(path) / 1048576:.2f} MB",
                    "type": ext[1:].upper(),
                })
    except OSError:
        pass
    return jsonify(folder=DOWNLOAD_FOLDER, files=items)


@app.get("/media/<path:filename>")
def media(filename):
    safe_name = os.path.basename(filename)
    response = send_from_directory(DOWNLOAD_FOLDER, safe_name, conditional=True)
    response.headers["Accept-Ranges"] = "bytes"
    return response


@app.post("/api/files/delete")
def delete_file():
    data = request.get_json(silent=True) or {}
    name = os.path.basename(str(data.get("name", "")))
    path = os.path.join(DOWNLOAD_FOLDER, name)
    if os.path.isfile(path):
        os.remove(path)
        return jsonify(status="deleted")
    return jsonify(error="File পাওয়া যায়নি"), 404


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=False, threaded=True)
