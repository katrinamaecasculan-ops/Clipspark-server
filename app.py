import os
import subprocess
import tempfile
from flask import Flask, request, send_file, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

def fmt_srt_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True})

@app.route("/api/clip", methods=["POST"])
def clip_video():
    data = request.get_json(force=True)
    url = data.get("url", "").strip()
    start = float(data.get("start", 0))
    end = float(data.get("end", start + 15))
    ratio = data.get("ratio", "9:16")
    crop_mode = data.get("cropMode", "fill")
    cam_corner = data.get("camCorner", "top-left")
    sub_style = data.get("subStyle", "hormozi")
    subtitles = data.get("subtitles", [])

    if not url:
        return jsonify({"error": "Missing url"}), 400

    duration = max(1.0, end - start)

    with tempfile.TemporaryDirectory() as tmp:
        raw_path = os.path.join(tmp, "raw.mp4")
        srt_path = os.path.join(tmp, "subs.srt")
        out_path = os.path.join(tmp, "clip.mp4")

        # 1. Download only the exact clip section with yt-dlp
        cmd_dl = [
            "yt-dlp",
            "-f", "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
            "--download-sections", f"*{start}-{end}",
            "--force-keyframes-at-cuts",
            "-o", raw_path,
            url
        ]
        subprocess.run(cmd_dl, check=True)

        # 2. Write SRT subtitles relative to clip start
        with open(srt_path, "w", encoding="utf-8") as f:
            for idx, sub in enumerate(subtitles, 1):
                s = max(0.0, float(sub.get("start", 0)) - start)
                e = max(s + 0.4, float(sub.get("end", s + 2)) - start)
                txt = str(sub.get("text", "")).strip()
                if txt:
                    f.write(f"{idx}\n{fmt_srt_time(s)} --> {fmt_srt_time(e)}\n{txt}\n\n")

        # 3. Build FFmpeg filter for 9:16 (fill / gaming-split) or 16:9 + subtitles
        if ratio == "9:16" and crop_mode == "gaming-split":
            x_expr = "0" if "left" in cam_corner else "iw*0.66"
            y_expr = "0" if "top" in cam_corner else "ih*0.64"
            vf = (
                f"[0:v]split=2[cam][game];"
                f"[cam]crop=iw*0.34:ih*0.36:{x_expr}:{y_expr},scale=1080:690:force_original_aspect_ratio=increase,crop=1080:690[top];"
                f"[game]scale=1080:1230:force_original_aspect_ratio=increase,crop=1080:1230[bot];"
                f"[top][bot]vstack=inputs=2[v]"
            )
            use_complex = True
        elif ratio == "9:16":
            vf = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
            use_complex = False
        else:
            vf = "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2"
            use_complex = False

        has_subs = sub_style != "none" and os.path.getsize(srt_path) > 0
        sub_filter = f"subtitles='{srt_path}':force_style='FontName=Arial,FontSize=20,PrimaryColour=&H0000FFFF,OutlineColour=&H00000000,Outline=2,Bold=1,Alignment=2,MarginV=70'"

        if use_complex:
            if has_subs:
                vf_full = f"{vf};[v]{sub_filter}[vout]"
                map_v = "[vout]"
            else:
                vf_full = vf
                map_v = "[v]"
            cmd_ff = [
                "ffmpeg", "-y", "-i", raw_path, "-t", str(duration),
                "-filter_complex", vf_full, "-map", map_v, "-map", "0:a?",
                "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", out_path
            ]
        else:
            vf_full = f"{vf},{sub_filter}" if has_subs else vf
            cmd_ff = [
                "ffmpeg", "-y", "-i", raw_path, "-t", str(duration),
                "-vf", vf_full, "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", out_path
            ]

        subprocess.run(cmd_ff, check=True)
        return send_file(out_path, mimetype="video/mp4", as_attachment=True, download_name="viral-clip.mp4")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
