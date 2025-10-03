# main.py
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import subprocess
import os
import uuid
import threading
import glob
import re
import shlex
from typing import List, Dict, Any

# -----------------------
# Configuration
# -----------------------
APP_ROOT = os.path.dirname(os.path.abspath(__file__))
DOWNLOAD_DIR = os.path.join(APP_ROOT, "downloads")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# -----------------------
# FastAPI + static mounts
# -----------------------
app = FastAPI()
app.mount("/static", StaticFiles(directory=os.path.join(APP_ROOT, "static")), name="static")
# Expose downloads directory so files (and thumbnails) can be served at /downloads/...
app.mount("/downloads", StaticFiles(directory=DOWNLOAD_DIR), name="downloads")

templates = Jinja2Templates(directory=os.path.join(APP_ROOT, "templates"))

# -----------------------
# In-memory task tracking
# Structure:
# tasks = {
#   task_id: {
#     "items": [
#         { "link": "...", "status": "queued/downloading/completed/error",
#           "progress": 0.0, "filename": None, "message": "" }
#     ]
#   }
# }
# -----------------------
tasks: Dict[str, Dict[str, Any]] = {}

# -----------------------
# Helper: sanitize user path (if allowing custom path)
# For now we only accept a path inside the project, but if user supplies an absolute
# path we will accept it (careful when exposing to a public network).
# -----------------------
def resolve_save_path(save_path_input: str) -> str:
    if not save_path_input:
        return DOWNLOAD_DIR
    # Expand ~ and environment vars
    p = os.path.expanduser(os.path.expandvars(save_path_input.strip()))
    # If path is relative, make it relative to project root
    if not os.path.isabs(p):
        p = os.path.join(APP_ROOT, p)
    os.makedirs(p, exist_ok=True)
    return p

# -----------------------
# Worker that runs yt-dlp for a single link and updates task item
# Uses flags to produce ONE media file (video -> mp4, audio -> chosen format)
# Also writes thumbnail + info json so /files can show metadata (optional)
# - no playlist expansion (--no-playlist)
# - force merge output to mp4 for video
# -----------------------
def download_worker(task_id: str, item_index: int, link: str, download_type: str,
                    resolution: str, audio_format: str, save_dir: str):
    item = tasks[task_id]["items"][item_index]
    item["status"] = "downloading"
    item["progress"] = 0.0
    item["message"] = ""
    item["filename"] = None

    # build base output path relative to save_dir
    base_output = os.path.join(save_dir, "%(title)s.%(ext)s")

    # Build command
    if download_type == "audio":
        # audio only: extract audio, convert to audio_format
        cmd = [
            "yt-dlp",
            "-x",
            "--audio-format", audio_format,
            "--audio-quality", "0",
            "-o", base_output,
            "--no-playlist",
            "--write-info-json",
            "--write-thumbnail",
            "--newline",  # force progress lines as newlines
            link,
        ]
    else:
        # video only: select bestvideo+bestaudio and merge to mp4
        fmt = "bestvideo+bestaudio/best"
        if resolution and resolution != "best":
            # resolution expected like "1080" or "720"
            # select bestvideo up to that height + bestaudio, fallback to best
            fmt = f"bestvideo[height<={resolution}]+bestaudio/best[height<={resolution}]"
        cmd = [
            "yt-dlp",
            "-f", fmt,
            "--merge-output-format", "mp4",
            "-o", base_output,
            "--no-playlist",
            "--write-info-json",
            "--write-thumbnail",
            "--newline",
            link,
        ]

    # Run subprocess and parse progress lines.
    # yt-dlp prints progress lines in various formats; we'll look for percentage patterns.
    try:
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)

        # Regex to find percentage like " 12.3%" or "100%"
        percent_re = re.compile(r"(\d{1,3}(?:\.\d+)?)%")

        # Also capture "Destination" line to infer filename when download starts
        dest_re = re.compile(r"Destination:\s*(.+)$")

        last_stdout = ""
        while True:
            line = process.stdout.readline()
            if not line:
                if process.poll() is not None:
                    break
                continue
            last_stdout = line.strip()
            # update progress if we can find a percentage
            m = percent_re.search(line)
            if m:
                try:
                    pct = float(m.group(1))
                    # clamp between 0 and 100
                    pct = max(0.0, min(100.0, pct))
                    item["progress"] = round(pct, 2)
                except Exception:
                    pass

            # try to capture destination filename
            m2 = dest_re.search(line)
            if m2:
                dest_path = m2.group(1).strip()
                # Sometimes Destination shows full path; if so, extract basename
                item["filename"] = os.path.basename(dest_path)

            # store last lines to message for debug if needed (trim)
            item["message"] = (item.get("message", "") + line)[-4000:]

        ret = process.wait()

        if ret == 0:
            # If filename wasn't captured from output, try to find produced file by looking for
            # the most recently modified media file in save_dir.
            if not item["filename"]:
                # Look for recently changed media files (mp4, mkv, webm, mp3, m4a, wav, opus)
                candidates = []
                for ext in ("mp4", "mkv", "webm", "mp3", "m4a", "wav", "opus"):
                    candidates.extend(glob.glob(os.path.join(save_dir, f"*.{ext}")))
                if candidates:
                    # pick the newest file
                    newest = max(candidates, key=os.path.getmtime)
                    item["filename"] = os.path.basename(newest)

            item["progress"] = 100.0
            item["status"] = "completed"
        else:
            item["status"] = "error"
            item["message"] = f"yt-dlp exited with code {ret}. Last output: {last_stdout}"
    except FileNotFoundError:
        item["status"] = "error"
        item["message"] = "yt-dlp not found. Make sure yt-dlp is installed and on PATH."
    except Exception as e:
        item["status"] = "error"
        item["message"] = f"Exception: {str(e)}"

# -----------------------
# Routes
# -----------------------

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.post("/download", response_class=HTMLResponse)
async def download_post(
    request: Request,
    link: str = Form(...),
    download_type: str = Form("video"),
    resolution: str = Form("best"),
    audio_format: str = Form("mp3"),
    save_path: str = Form("")  # optional custom path
):
    """
    Accepts:
    - link: single or multiple links (newline or comma separated)
    - download_type: "video" or "audio"
    - resolution: "best" or numeric like "1080"
    - audio_format: "mp3", "m4a", "opus", etc.
    - save_path: optional (if empty, uses downloads/)
    """
    # Create a new task
    task_id = str(uuid.uuid4())
    tasks[task_id] = {"items": []}

    # Resolve save path (use DOWNLOAD_DIR by default)
    save_dir = resolve_save_path(save_path)

    # Normalize links: accept newline or comma separated
    raw_links = []
    for part in link.splitlines():
        # split by commas inside each line too
        for sub in part.split(","):
            sub = sub.strip()
            if sub:
                raw_links.append(sub)

    if not raw_links:
        return templates.TemplateResponse("index.html", {"request": request, "message": "No valid links provided."})

    # Initialize item entries and start a thread per link
    for ln in raw_links:
        item = {"link": ln, "status": "queued", "progress": 0.0, "filename": None, "message": ""}
        tasks[task_id]["items"].append(item)
        idx = len(tasks[task_id]["items"]) - 1
        t = threading.Thread(target=download_worker, args=(task_id, idx, ln, download_type, resolution, audio_format, save_dir))
        t.daemon = True
        t.start()

    message = f"Started {len(raw_links)} download(s). Task ID: {task_id}"
    return templates.TemplateResponse("index.html", {"request": request, "message": message, "task_id": task_id})

@app.get("/progress/{task_id}")
async def progress(task_id: str):
    if task_id not in tasks:
        return JSONResponse({"error": "invalid task id"}, status_code=404)
    return JSONResponse(tasks[task_id])

@app.get("/files", response_class=HTMLResponse)
async def list_files(request: Request):
    """
    Reads downloads/ (or configured save folders) and compiles a list of media files.
    If yt-dlp wrote .info.json and thumbnails, attempt to show title, duration, thumbnail.
    We look for .info.json files and match them to existing media files.
    """
    entries = []

    # First try to use metadata JSON files created by yt-dlp (preferred)
    json_files = glob.glob(os.path.join(DOWNLOAD_DIR, "*.info.json"))

    # Map base (without ext) to metadata
    for jf in json_files:
        try:
            with open(jf, "r", encoding="utf-8") as fh:
                info = fh.read()
            info_json = {}
            try:
                import json as _json
                info_json = _json.loads(info)
            except Exception:
                info_json = {}
            base = os.path.splitext(jf)[0]
            # Find a matching media file next to this base
            media_file = None
            media_size = None
            for ext in ("mp4", "mkv", "webm", "mp3", "m4a", "wav", "opus"):
                candidate = f"{base}.{ext}"
                if os.path.exists(candidate):
                    media_file = os.path.basename(candidate)
                    media_size = round(os.path.getsize(candidate) / (1024 * 1024), 2)
                    break
            # find thumbnail
            thumbnail = None
            for ext in ("jpg", "png", "webp"):
                candidate = f"{base}.{ext}"
                if os.path.exists(candidate):
                    thumbnail = os.path.basename(candidate)
                    break

            if media_file:
                entries.append({
                    "title": info_json.get("title") or media_file,
                    "duration": info_json.get("duration_string") or info_json.get("duration") or "",
                    "filename": media_file,
                    "size": f"{media_size} MB" if media_size is not None else "N/A",
                    "thumbnail": thumbnail
                })
        except Exception:
            continue

    # Additionally, include media files that have no .info.json (possible if metadata not saved)
    media_files = []
    for ext in ("mp4", "mkv", "webm", "mp3", "m4a", "wav", "opus"):
        media_files.extend(glob.glob(os.path.join(DOWNLOAD_DIR, f"*.{ext}")))

    # Add media files that are not already in entries
    known_filenames = {e["filename"] for e in entries if e.get("filename")}
    for m in media_files:
        name = os.path.basename(m)
        if name in known_filenames:
            continue
        size = round(os.path.getsize(m) / (1024 * 1024), 2)
        entries.append({
            "title": name,
            "duration": "",
            "filename": name,
            "size": f"{size} MB",
            "thumbnail": None
        })

    # Sort by filename (or you can change to date)
    entries.sort(key=lambda e: e.get("filename") or "")

    return templates.TemplateResponse("files.html", {"request": request, "files": entries})

@app.get("/download-file/{filename}")
async def download_file(filename: str):
    filepath = os.path.join(DOWNLOAD_DIR, filename)
    if os.path.exists(filepath) and os.path.isfile(filepath):
        return FileResponse(filepath, filename=filename)
    return JSONResponse({"error": "file not found"}, status_code=404)

@app.get("/delete-file/{filename}")
async def delete_file(filename: str):
    filepath = os.path.join(DOWNLOAD_DIR, filename)
    # Also attempt to remove corresponding .info.json and thumbnail
    base = os.path.splitext(filepath)[0]
    try:
        if os.path.exists(filepath):
            os.remove(filepath)
        # remove .info.json if exists
        jf = f"{base}.info.json"
        if os.path.exists(jf):
            os.remove(jf)
        # thumbnails
        for ext in ("jpg", "png", "webp"):
            tf = f"{base}.{ext}"
            if os.path.exists(tf):
                os.remove(tf)
        return RedirectResponse("/files", status_code=303)
    except Exception as e:
        return JSONResponse({"error": f"could not delete: {str(e)}"}, status_code=500)
