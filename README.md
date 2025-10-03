# yt_dlp_webui 🎬🎶  
A simple **web-based UI** for [yt-dlp](https://github.com/yt-dlp/yt-dlp) built with **FastAPI**.  
Download YouTube videos or audio with ease, choose formats, track progress, and manage downloads.

---

## 🚀 Features
- 🎥 Download **video** or 🎵 **audio only** (no extra files).
- 📂 Saves to `downloads/` folder by default (custom save path optional).
- 📑 View and download files via `/files`.
- 📝 Batch downloads (paste multiple links at once).
- 🎛 Choose **resolution/format** before downloading.
- ⏳ Progress tracking with task IDs.
- 🌐 Simple browser-based UI (works in Chrome, Firefox, Edge, etc).

---

## 📦 Requirements
- Python 3.8+  
- Installed dependencies:
  ```bash
  pip install fastapi uvicorn jinja2 yt-dlp

yt_dlp_webui/
│── main.py
│── templates/
│   ├── index.html
│   ├── files.html
│── static/
│   └── style.css
│── downloads/   # default folder for downloaded files

▶️ How to Run

Clone this project or download the files.

Install dependencies:

pip install -r requirements.txt


(or install manually as shown above)

Start the server:

uvicorn main:app --reload


Open your browser and go to:

http://127.0.0.1:8000

💻 Usage
Download

Paste one or multiple video links.

Choose:

Video (MP4)

Audio (MP3)

(Optional) Enter a custom save path.

Click Download → progress will show.

Browse Files

Open:

http://127.0.0.1:8000/files


View all completed downloads.

Click links to download directly.

📌 Notes

Default save folder is downloads/.

Custom save paths will create subfolders if they don’t exist.

Progress tracking is basic polling for now (WebSocket upgrade planned).

🔮 Future Improvements

Live progress bar (WebSocket or JS polling).

UI styling (style.css) for a better look.

Playlist handling & metadata previews.

User-defined filename templates.

🛠️ Credits

FastAPI
 – web framework

yt-dlp
 – video downloader# yt_dlp-frontend
