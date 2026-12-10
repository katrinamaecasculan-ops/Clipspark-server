# ClipSpark AI — Personal Clip Server

Deploy this small server so **ClipSpark AI** can export 1-click MP4 clips (9:16, Gaming Facecam Split, and burned-in subtitles) directly from YouTube links on your iPad.

## Quick Setup (Free / Docker)
1. Upload this folder to **Render.com** (Web Service -> Docker) or **Railway.app** (or run locally with `docker build -t clipspark . && docker run -p 8080:8080 clipspark`).
2. Copy your deployed `https://...` server URL.
3. In **ClipSpark AI**, tap **AI Key Active** -> paste the URL into **Personal Clip Server URL** -> tap **Save Key**.
4. Now tapping **Export Clip with Subtitles** on any YouTube link downloads the finished MP4 directly!
