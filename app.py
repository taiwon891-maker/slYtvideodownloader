import json
import os
import re
import shutil
import tempfile
import requests
from flask import (
    Flask,
    after_this_request,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
)

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "change-this-in-render-env")

YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "")
ADMIN_USER = os.getenv("ADMIN_USER", "admin")
ADMIN_PASS = os.getenv("ADMIN_PASS", "change-me")
SETTINGS_FILE = os.getenv("SETTINGS_FILE", "/tmp/settings.json")


def load_settings():
    defaults = {
        "adsterra_head_script": "",
        "adsterra_banner_script": "",
        "custom_header_title": "YouTube Player & Downloader",
    }
    if not os.path.exists(SETTINGS_FILE):
        return defaults
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return {**defaults, **data}
    except Exception:
        return defaults


def save_settings(data):
    os.makedirs(os.path.dirname(SETTINGS_FILE) or ".", exist_ok=True)
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


def safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]+', "_", name or "media").strip()
    return cleaned[:80] or "media"


@app.route("/")
def index():
    return render_template("index.html", settings=load_settings())


@app.route("/search")
def search():
    if not YOUTUBE_API_KEY:
        return jsonify({"videos": [], "nextPageToken": "", "error": "YOUTUBE_API_KEY missing"}), 500

    query = request.args.get("q", "Bangla hit songs")
    page_token = request.args.get("pageToken", "")
    url = "https://www.googleapis.com/youtube/v3/search"
    params = {
        "part": "snippet",
        "maxResults": 12,
        "q": query,
        "type": "video",
        "pageToken": page_token,
        "key": YOUTUBE_API_KEY,
    }

    try:
        r = requests.get(url, params=params, timeout=10)
        r.raise_for_status()
        data = r.json()
        videos = []
        for item in data.get("items", []):
            vid = item.get("id", {}).get("videoId")
            snippet = item.get("snippet")
            if vid and snippet:
                thumbs = snippet.get("thumbnails", {})
                thumb = (
                    thumbs.get("high", {}).get("url")
                    or thumbs.get("medium", {}).get("url")
                    or thumbs.get("default", {}).get("url", "")
                )
                videos.append({
                    "title": snippet.get("title", ""),
                    "thumbnail": thumb,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "videoId": vid,
                    "channel": snippet.get("channelTitle", ""),
                })
        return jsonify({"videos": videos, "nextPageToken": data.get("nextPageToken", "")})
    except Exception as e:
        return jsonify({"videos": [], "nextPageToken": "", "error": str(e)}), 500


@app.route("/get_proxy_stream")
def get_proxy_stream():
    video_id = request.args.get("id", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
        return jsonify({"status": "error", "message": "Invalid video id"}), 400

    invidious_instances = [
        f"https://yewtu.be/api/v1/videos/{video_id}",
        f"https://invidious.nerdvpn.de/api/v1/videos/{video_id}",
    ]

    for instance_url in invidious_instances:
        try:
            r = requests.get(instance_url, timeout=6)
            if r.status_code == 200:
                data = r.json()
                format_streams = data.get("formatStreams", [])
                if format_streams:
                    return jsonify({
                        "status": "success",
                        "stream_url": format_streams[-1].get("url"),
                    })
        except Exception:
            continue

    return jsonify({"status": "error", "message": "Stream extraction failed"}), 502


@app.route("/download")
def download_media():
    video_id = request.args.get("id", "").strip()
    fmt = request.args.get("format", "mp4").lower()
    quality = request.args.get("quality", "720").lower()

    if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
        return jsonify({"status": "error", "message": "Invalid video id"}), 400
    if fmt not in ("mp4", "mp3"):
        fmt = "mp4"

    tmp_dir = tempfile.mkdtemp(prefix="ytdl_")
    url = f"https://www.youtube.com/watch?v={video_id}"
    has_ffmpeg = shutil.which("ffmpeg") is not None

    try:
        import yt_dlp

        if fmt == "mp3" and has_ffmpeg:
            ydl_opts = {
                "format": "bestaudio/best",
                "outtmpl": os.path.join(tmp_dir, "%(title)s.%(ext)s"),
                "noplaylist": True,
                "quiet": True,
                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }],
            }
            target_ext = ".mp3"
            mimetype = "audio/mpeg"
        else:
            if quality == "1080":
                fmt_selector = "best[height<=1080][ext=mp4]/best[ext=mp4]/best"
            elif quality == "720":
                fmt_selector = "best[height<=720][ext=mp4]/best[ext=mp4]/best"
            else:
                fmt_selector = "best[ext=mp4]/best"

            ydl_opts = {
                "format": fmt_selector,
                "outtmpl": os.path.join(tmp_dir, "%(title)s.%(ext)s"),
                "noplaylist": True,
                "quiet": True,
            }
            target_ext = ".mp4"
            mimetype = "video/mp4"

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            base_path = os.path.splitext(ydl.prepare_filename(info))[0]
            downloaded_path = base_path + target_ext
            if not os.path.exists(downloaded_path):
                files = [
                    os.path.join(tmp_dir, f)
                    for f in os.listdir(tmp_dir)
                    if not f.endswith(".part")
                ]
                if not files:
                    return jsonify({"status": "error", "message": "File not created"}), 500
                downloaded_path = files[0]
                target_ext = os.path.splitext(downloaded_path)[1] or target_ext

        download_name = safe_filename(info.get("title", video_id)) + target_ext

        @after_this_request
        def cleanup(response):
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return response

        return send_file(
            downloaded_path,
            as_attachment=True,
            download_name=download_name,
            mimetype=mimetype,
        )
    except Exception as e:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/admin", methods=["GET", "POST"])
def admin():
    if request.method == "POST":
        if (
            request.form.get("username") == ADMIN_USER
            and request.form.get("password") == ADMIN_PASS
        ):
            session["logged_in"] = True
            return redirect("/admin/dashboard")
        return "Invalid login", 401
    if session.get("logged_in"):
        return redirect("/admin/dashboard")
    return """
    <form method="post" style="max-width:320px;margin:40px auto;font-family:sans-serif">
      <input name="username" placeholder="Username" required style="width:100%;padding:8px;margin-bottom:8px">
      <input name="password" type="password" placeholder="Password" required style="width:100%;padding:8px;margin-bottom:8px">
      <button type="submit" style="width:100%;padding:8px">Login</button>
    </form>
    """


@app.route("/admin/dashboard", methods=["GET", "POST"])
def admin_dashboard():
    if not session.get("logged_in"):
        return redirect("/admin")
    settings = load_settings()
    if request.method == "POST":
        settings = {
            "adsterra_head_script": request.form.get("adsterra_head_script", ""),
            "adsterra_banner_script": request.form.get("adsterra_banner_script", ""),
            "custom_header_title": request.form.get("custom_header_title", ""),
        }
        save_settings(settings)
    return f"""
    <form method="post" style="max-width:600px;margin:24px auto;font-family:sans-serif">
      <h3>{settings['custom_header_title']}</h3>
      <input name="custom_header_title" value="{settings['custom_header_title']}" style="width:100%;padding:8px;margin-bottom:8px"><br>
      <textarea name="adsterra_head_script" rows="4" style="width:100%;padding:8px;margin-bottom:8px">{settings['adsterra_head_script']}</textarea><br>
      <textarea name="adsterra_banner_script" rows="4" style="width:100%;padding:8px;margin-bottom:8px">{settings['adsterra_banner_script']}</textarea><br>
      <button type="submit" style="padding:8px 16px">Save</button>
      <a href="/admin/logout" style="margin-left:12px">Logout</a>
    </form>
    """


@app.route("/admin/logout")
def admin_logout():
    session.pop("logged_in", None)
    return redirect("/admin")
