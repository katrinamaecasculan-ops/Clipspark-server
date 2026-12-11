import io
import os
import subprocess
import tempfile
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

        # Try multiple YouTube player clients with Node.js runtime
        clients_to_try = [
            "youtube:player_client=tv_embedded,android",
            "youtube:player_client=ios,mweb"
        ]
        dl_ok = False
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
                "-f", "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]/best",
                "--merge-output-format", "mp4",
                "--download-sections", f"*{start}-{start + duration}",
                "--force-keyframes-at-cuts",
                "-o", raw_path,
                url
            ]
            dl_res = subprocess.run(cmd_dl, capture_output=True, text=True)
            if dl_res.returncode == 0 and os.path.exists(raw_path):
                dl_ok = True
                break
            last_err = (dl_res.stderr or dl_res.stdout or "yt-dlp failed")[-350:]

        if not dl_ok:
            if "429" in last_err or "403" in last_err:
                return jsonify({
                    "error": "YouTube blocked Render's shared IP (429/403). Add YOUTUBE_COOKIES in Render Environment Variables, or upload the downloaded MP4 directly in ClipSpark AI."
                }), 500
            return jsonify({"error": f"Download failed: {last_err}"}), 500

        # Write SRT subtitles relative to clip start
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

        # Build FFmpeg filter (720p vertical 720x1280 or 1280x720)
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
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-threads", "2",
                "-c:a", "aac", "-movflags", "+faststart", out_path
            ]
        else:
            vf_full = f"{vf},{sub_filter}" if apply_subs else vf
            cmd_ff = [
                "ffmpeg", "-y", "-i", raw_path, "-t", str(duration),
                "-vf", vf_full,
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-threads", "2",
                "-c:a", "aac", "-movflags", "+faststart", out_path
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
