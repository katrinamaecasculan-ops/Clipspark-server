import io
import os
import re
import subprocess
import tempfile
import requests
from flask import Flask, request, send_file, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": "*"}})

def fmt_srt_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def extract_yt_id(url: str):
    m = re.search(r"(?:v=|youtu\.be/|shorts/|live/)([a-zA-Z0-9_-]{11})", url)
    return m.group(1) if m else None

def has_audio(path: str) -> bool:
    if not os.path.exists(path) or os.path.getsize(path) < 1000:
        return False
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-select_streams", "a",
        "-show_entries", "stream=codec_type", "-of", "csv=p=0", path
    ], capture_output=True, text=True)
    return bool(probe.stdout.strip())

def download_with_ytdlp(url, start, duration, raw_path, extra_cookies):
    clients_to_try = [
        "youtube:player_client=tv_embedded,android",
        "youtube:player_client=ios,mweb"
    ]
    last_err = ""
    for client_arg in clients_to_try:
        if os.path.exists(raw_path):
            os.remove(raw_path)
        cmd_dl = [
            "yt-dlp",
            "--no-playlist",
            "--js-runtimes", "node",
            "--extractor-args", client_arg,
            *extra_cookies,
            "-f", "bestvideo[height<=720]+bestaudio/best[height<=720][acodec!=none]/best[acodec!=none]",
            "--merge-output-format", "mp4",
            "--download-sections", f"*{start}-{start + duration}",
            "--force-keyframes-at-cuts",
            "-o", raw_path,
            url
        ]
        res = subprocess.run(cmd_dl, capture_output=True, text=True)
        if res.returncode == 0 and has_audio(raw_path):
            return True, ""
        last_err = (res.stderr or res.stdout or "yt-dlp failed")[-300:]
    return False, last_err

def download_with_pytubefix(url, start, duration, raw_path):
    try:
        from pytubefix import YouTube
        for client in ("ANDROID_VR", "IOS", "WEB"):
            try:
                yt = YouTube(url, client=client)
                stream = yt.streams.filter(progressive=True, file_extension="mp4").order_by("resolution").desc().first()
                if not stream:
                    continue
                cut_res = subprocess.run([
                    "ffmpeg", "-y", "-ss", str(start), "-t", str(duration),
                    "-i", stream.url, "-c", "copy", raw_path
                ], capture_output=True, text=True)
                if cut_res.returncode == 0 and os.path.exists(raw_path) and os.path.getsize(raw_path) > 1000:
                    return True, ""
            except Exception as e:
                last = str(e)
        return False, last if "last" in locals() else "pytubefix failed"
    except Exception as e:
        return False, str(e)

def download_with_piped(url, start, duration, raw_path):
    vid = extract_yt_id(url)
    if not vid:
        return False, "No YouTube ID"
    instances = [
        "https://pipedapi.kavin.rocks",
        "https://pipedapi.adminforge.de"
    ]
    for base in instances:
        try:
            r = requests.get(f"{base}/streams/{vid}", timeout=12)
            if not r.ok:
                continue
            d = r.json()
            prog_streams = [s for s in d.get("videoStreams", []) if s.get("videoOnly") is False]
            if prog_streams:
                v_url = prog_streams[0]["url"]
                cut_res = subprocess.run([
                    "ffmpeg", "-y", "-ss", str(start), "-t", str(duration),
                    "-i", v_url, "-c", "copy", raw_path
                ], capture_output=True, text=True)
                if cut_res.returncode == 0 and has_audio(raw_path):
                    return True, ""
            v_only = [s for s in d.get("videoStreams", []) if s.get("url")]
            a_only = [s for s in d.get("audioStreams", []) if s.get("url")]
            if v_only and a_only:
                v_pick = next((s for s in v_only if (s.get("height") or 0) <= 720), v_only[0])
                a_pick = a_only[0]
                cut_res = subprocess.run([
                    "ffmpeg", "-y",
                    "-ss", str(start), "-t", str(duration), "-i", v_pick["url"],
                    "-ss", str(start), "-t", str(duration), "-i", a_pick["url"],
                    "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", raw_path
                ], capture_output=True, text=True)
                if cut_res.returncode == 0 and has_audio(raw_path):
                    return True, ""
        except Exception:
            continue
    return False, "Piped instances unavailable"

@app.route("/", methods=["GET"])
def home():
    if os.path.exists("index.html"):
        return send_file("index.html", mimetype="text/html")
    return jsonify({"ok": True, "service": "clipspark-server"})

@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True, "service": "clipspark-server"})

@app.route("/api/clip", methods=["POST"])
def clip_video():
    data = request.get_json(force=True)
    url = data.get("url", "").strip()
    start = max(0.0, float(data.get("start", 0)))
    end = max(start + 1.0, float(data.get("end", start + 15)))
    ratio = data.get("ratio", "9:16")
    crop_mode = data.get("cropMode", "fill")
    cam_corner = data.get("camCorner", "top-left")
    sub_style = data.get("subStyle", "hormozi")
    subtitles = data.get("subtitles", [])

    if not url:
        return jsonify({"error": "Missing url"}), 400

    duration = min(180.0, max(1.0, end - start))

    with tempfile.TemporaryDirectory() as tmp:
        raw_path = os.path.join(tmp, "raw.mp4")
        srt_path = os.path.join(tmp, "subs.srt")
        out_path = os.path.join(tmp, "clip.mp4")
        cookies_path = os.path.join(tmp, "cookies.txt")

        cookies_env = os.environ.get("YOUTUBE_COOKIES", "").strip()
        extra_cookies = []
        if cookies_env:
            with open(cookies_path, "w", encoding="utf-8") as cf:
                cf.write(cookies_env)
            extra_cookies = ["--cookies", cookies_path]

        ok, err1 = download_with_ytdlp(url, start, duration, raw_path, extra_cookies)
        if not ok:
            ok, err2 = download_with_pytubefix(url, start, duration, raw_path)
        if not ok:
            ok, err3 = download_with_piped(url, start, duration, raw_path)
        if not ok:
            return jsonify({
                "error": f"YouTube blocked Render's IP on all 3 downloaders ({err1[:120]}). Add YOUTUBE_COOKIES in Render Environment or upload the MP4 directly."
            }), 500

        has_subs = False
        with open(srt_path, "w", encoding="utf-8") as f:
            line_num = 1
            for sub in subtitles:
                s = max(0.0, float(sub.get("start", 0)) - start)
                e = max(s + 0.4, float(sub.get("end", s + 2)) - start)
                txt = str(sub.get("text", "")).strip()
                if txt and s < duration:
                    if sub_style == "hormozi":
                        txt = txt.upper()
                    f.write(f"{line_num}\n{fmt_srt_time(s)} --> {fmt_srt_time(min(duration, e))}\n{txt}\n\n")
                    line_num += 1
                    has_subs = True

        if ratio == "9:16" and crop_mode == "gaming-split":
            x_expr = "0" if "left" in cam_corner else "iw*0.66"
            y_expr = "0" if "top" in cam_corner else "ih*0.64"
            vf = (
                f"[0:v]split=2[cam][game];"
                f"[cam]crop=iw*0.34:ih*0.36:{x_expr}:{y_expr},scale=720:460:force_original_aspect_ratio=increase,crop=720:460[top];"
                f"[game]scale=720:820:force_original_aspect_ratio=increase,crop=720:820[bot];"
                f"[top][bot]vstack=inputs=2[v]"
            )
            use_complex = True
        elif ratio == "9:16" and crop_mode == "fit-blur":
            vf = (
                "[0:v]split=2[bg][fg];"
                "[bg]scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,boxblur=16:2[bgb];"
                "[fg]scale=720:1280:force_original_aspect_ratio=decrease[fgb];"
                "[bgb][fgb]overlay=(W-w)/2:(H-h)/2[v]"
            )
            use_complex = True
        elif ratio == "9:16":
            vf = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280"
            use_complex = False
        else:
            vf = "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2"
            use_complex = False

        srt_escaped = srt_path.replace("\\", "/").replace(":", "\\:")
        if sub_style == "hormozi":
            style_str = "FontName=DejaVu Sans,FontSize=20,PrimaryColour=&H0000FFFF,OutlineColour=&H00000000,Outline=2,Shadow=1,Bold=1,Alignment=2,MarginV=55"
        elif sub_style == "karaoke":
            style_str = "FontName=DejaVu Sans,FontSize=18,PrimaryColour=&H00FFFFFF,BackColour=&H998B5CF6,BorderStyle=4,Outline=0,Bold=1,Alignment=2,MarginV=55"
        else:
            style_str = "FontName=DejaVu Sans,FontSize=16,PrimaryColour=&H00FFFFFF,BackColour=&H80000000,BorderStyle=4,Outline=0,Alignment=2,MarginV=45"

        apply_subs = (sub_style != "none") and has_subs
        sub_filter = f"subtitles='{srt_escaped}':force_style='{style_str}'"

        if use_complex:
            if apply_subs:
                vf_full = f"{vf};[v]{sub_filter}[vout]"
                map_v = "[vout]"
            else:
                vf_full = vf
                map_v = "[v]"
            cmd_ff = [
                "ffmpeg", "-y", "-i", raw_path, "-t", str(duration),
                "-filter_complex", vf_full, "-map", map_v, "-map", "0:a?",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p", "-threads", "2",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", "-movflags", "+faststart", out_path
            ]
        else:
            vf_full = f"{vf},{sub_filter}" if apply_subs else vf
            cmd_ff = [
                "ffmpeg", "-y", "-i", raw_path, "-t", str(duration),
                "-vf", vf_full,
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p", "-threads", "2",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", "-movflags", "+faststart", out_path
            ]

        ff_res = subprocess.run(cmd_ff, capture_output=True, text=True)
        if ff_res.returncode != 0 or not os.path.exists(out_path):
            err_msg = (ff_res.stderr or "ffmpeg failed")[-300:]
            return jsonify({"error": f"Render failed: {err_msg}"}), 500

        with open(out_path, "rb") as f:
            video_bytes = io.BytesIO(f.read())
        video_bytes.seek(0)
        return send_file(video_bytes, mimetype="video/mp4", as_attachment=True, download_name="viral-clip.mp4")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
