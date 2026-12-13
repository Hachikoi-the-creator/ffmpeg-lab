"""FFmpeg Lab — local web UI for exploring FFmpeg capabilities."""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import uuid
from datetime import timedelta
from pathlib import Path

from flask import (
    Flask,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.utils import secure_filename

BASE = Path(__file__).resolve().parent
UPLOADS = BASE / "uploads"
OUTPUTS = BASE / "outputs"
UPLOADS.mkdir(exist_ok=True)
OUTPUTS.mkdir(exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 512 * 1024 * 1024  # 512 MB


# --- PIN gate ---------------------------------------------------------------
# The PIN comes from FFLAB_PIN, else from .pin (created with 6 random digits on
# first run). The session key lives in .secret_key so logins survive restarts.

def _read_or_create(path: Path, make) -> str:
    if path.is_file():
        value = path.read_text().strip()
        if value:
            return value
    value = make()
    path.write_text(value + "\n")
    path.chmod(0o600)
    return value


PIN = os.environ.get("FFLAB_PIN") or _read_or_create(
    BASE / ".pin", lambda: f"{secrets.randbelow(10**6):06d}"
)
app.secret_key = _read_or_create(BASE / ".secret_key", lambda: secrets.token_hex(32))
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)

# Global throttle: behind a tunnel every client looks like 127.0.0.1, so a
# per-IP limit would be useless. 5 wrong PINs lock the login for 5 minutes.
MAX_FAILS = 5
LOCK_SECONDS = 300
_fail_lock = threading.Lock()
_fails = 0
_locked_until = 0.0

OPEN_ENDPOINTS = {"login", "static"}


@app.before_request
def require_pin():
    if session.get("authed") or request.endpoint in OPEN_ENDPOINTS:
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": "PIN required", "login": url_for("login")}), 401
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    global _fails, _locked_until
    error = None
    if request.method == "POST":
        with _fail_lock:
            now = time.monotonic()
            if now < _locked_until:
                wait = int(_locked_until - now) + 1
                error = f"Too many wrong PINs. Try again in {wait}s."
            elif hmac.compare_digest(
                (request.form.get("pin") or "").strip().encode(), PIN.encode()
            ):
                _fails = 0
                session.clear()
                session.permanent = True
                session["authed"] = True
                return redirect(url_for("index"))
            else:
                _fails += 1
                if _fails >= MAX_FAILS:
                    _fails = 0
                    _locked_until = now + LOCK_SECONDS
                    error = f"Too many wrong PINs. Locked for {LOCK_SECONDS // 60} minutes."
                else:
                    error = "Wrong PIN."
    return render_template("login.html", error=error), (401 if error else 200)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def ffmpeg_bin() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise RuntimeError("ffmpeg not found on PATH")
    return path


def ffprobe_bin() -> str:
    path = shutil.which("ffprobe")
    if not path:
        raise RuntimeError("ffprobe not found on PATH")
    return path


def run_cmd(cmd: list[str], timeout: int = 300) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def clean_stem(name: str) -> str:
    stem = Path(secure_filename(name) or "file").stem
    return SAFE_NAME.sub("_", stem)[:80] or "file"


def save_upload(file_storage) -> Path:
    if not file_storage or not file_storage.filename:
        raise ValueError("No file uploaded")
    ext = Path(file_storage.filename).suffix.lower()
    dest = UPLOADS / f"{new_id()}_{clean_stem(file_storage.filename)}{ext}"
    file_storage.save(dest)
    return dest


def out_path(stem: str, ext: str) -> Path:
    if not ext.startswith("."):
        ext = f".{ext}"
    return OUTPUTS / f"{new_id()}_{SAFE_NAME.sub('_', stem)[:60]}{ext}"


def file_payload(path: Path) -> dict:
    return {
        "name": path.name,
        "url": f"/outputs/{path.name}",
        "size": path.stat().st_size,
    }


def require_ffmpeg_ok() -> dict | None:
    try:
        ffmpeg_bin()
        ffprobe_bin()
    except RuntimeError as exc:
        return {"error": str(exc)}
    return None


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/health")
def health():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify({"ok": False, **missing}), 500
    code, out, err = run_cmd([ffmpeg_bin(), "-version"])
    version = (out or err).splitlines()[0] if (out or err) else "unknown"
    return jsonify({"ok": True, "ffmpeg": version})


@app.get("/outputs/<path:filename>")
def download_output(filename: str):
    safe = Path(filename).name
    path = OUTPUTS / safe
    if not path.is_file():
        abort(404)
    return send_from_directory(OUTPUTS, safe, as_attachment=True)


@app.post("/api/probe")
def probe():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    cmd = [
        ffprobe_bin(),
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(src),
    ]
    code, out, err = run_cmd(cmd)
    if code != 0:
        return jsonify({"error": err or "ffprobe failed", "command": cmd}), 400
    data = json.loads(out)
    return jsonify({"ok": True, "probe": data, "command": " ".join(cmd)})


@app.post("/api/convert-image")
def convert_image():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    fmt = (request.form.get("format") or "jpg").lower().lstrip(".")
    quality = request.form.get("quality", "2")
    width = request.form.get("width", "").strip()
    height = request.form.get("height", "").strip()

    allowed = {"jpg", "jpeg", "png", "webp", "bmp", "gif", "tiff", "avif"}
    if fmt not in allowed:
        return jsonify({"error": f"Unsupported format: {fmt}"}), 400
    if fmt == "jpeg":
        fmt = "jpg"

    dest = out_path(clean_stem(src.name), fmt)
    cmd = [ffmpeg_bin(), "-y", "-i", str(src)]

    vf = []
    if width or height:
        w = width or "-1"
        h = height or "-1"
        vf.append(f"scale={w}:{h}")
    if vf:
        cmd += ["-vf", ",".join(vf)]

    if fmt in {"jpg", "webp"}:
        try:
            q = max(1, min(31, int(quality)))
        except ValueError:
            q = 2
        cmd += ["-q:v", str(q)]

    cmd.append(str(dest))
    code, _out, err = run_cmd(cmd)
    if code != 0 or not dest.exists():
        return jsonify({"error": err or "conversion failed", "command": " ".join(cmd)}), 400
    return jsonify({"ok": True, "file": file_payload(dest), "command": " ".join(cmd)})


@app.post("/api/convert-audio")
def convert_audio():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    fmt = (request.form.get("format") or "mp3").lower().lstrip(".")
    bitrate = request.form.get("bitrate", "192k")
    sample_rate = request.form.get("sample_rate", "").strip()
    channels = request.form.get("channels", "").strip()

    allowed = {"mp3", "wav", "flac", "aac", "ogg", "m4a", "opus", "wma"}
    if fmt not in allowed:
        return jsonify({"error": f"Unsupported format: {fmt}"}), 400

    dest = out_path(clean_stem(src.name), fmt)
    cmd = [ffmpeg_bin(), "-y", "-i", str(src)]

    codec_map = {
        "mp3": ["-c:a", "libmp3lame", "-b:a", bitrate],
        "aac": ["-c:a", "aac", "-b:a", bitrate],
        "m4a": ["-c:a", "aac", "-b:a", bitrate],
        "ogg": ["-c:a", "libvorbis", "-b:a", bitrate],
        "opus": ["-c:a", "libopus", "-b:a", bitrate],
        "flac": ["-c:a", "flac"],
        "wav": ["-c:a", "pcm_s16le"],
        "wma": ["-c:a", "wmav2", "-b:a", bitrate],
    }
    cmd += codec_map[fmt]

    if sample_rate:
        cmd += ["-ar", sample_rate]
    if channels:
        cmd += ["-ac", channels]

    cmd.append(str(dest))
    code, _out, err = run_cmd(cmd)
    if code != 0 or not dest.exists():
        return jsonify({"error": err or "conversion failed", "command": " ".join(cmd)}), 400
    return jsonify({"ok": True, "file": file_payload(dest), "command": " ".join(cmd)})


@app.post("/api/convert-video")
def convert_video():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    fmt = (request.form.get("format") or "mp4").lower().lstrip(".")
    crf = request.form.get("crf", "23")
    preset = request.form.get("preset", "medium")
    scale = request.form.get("scale", "").strip()
    audio = request.form.get("audio", "keep")

    allowed = {"mp4", "webm", "mkv", "avi", "mov", "gif"}
    if fmt not in allowed:
        return jsonify({"error": f"Unsupported format: {fmt}"}), 400

    dest = out_path(clean_stem(src.name), fmt)
    cmd = [ffmpeg_bin(), "-y", "-i", str(src)]

    if fmt == "gif":
        fps = request.form.get("fps", "12")
        width = request.form.get("width", "480")
        cmd += [
            "-vf",
            f"fps={fps},scale={width}:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse",
            "-loop",
            "0",
        ]
    else:
        vcodec = "libx264" if fmt != "webm" else "libvpx-vp9"
        cmd += ["-c:v", vcodec]
        if vcodec == "libx264":
            cmd += ["-crf", crf, "-preset", preset, "-pix_fmt", "yuv420p"]
        else:
            cmd += ["-crf", crf, "-b:v", "0"]
        if scale:
            cmd += ["-vf", f"scale={scale}"]
        if audio == "strip":
            cmd += ["-an"]
        else:
            cmd += ["-c:a", "aac" if fmt != "webm" else "libopus", "-b:a", "128k"]

    cmd.append(str(dest))
    code, _out, err = run_cmd(cmd, timeout=600)
    if code != 0 or not dest.exists():
        return jsonify({"error": err or "conversion failed", "command": " ".join(cmd)}), 400
    return jsonify({"ok": True, "file": file_payload(dest), "command": " ".join(cmd)})


@app.post("/api/cut")
def cut_media():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    start = (request.form.get("start") or "0").strip()
    duration = (request.form.get("duration") or "").strip()
    end = (request.form.get("end") or "").strip()
    mode = request.form.get("mode", "copy")  # copy | reencode
    out_fmt = (request.form.get("format") or src.suffix.lstrip(".") or "mp4").lower()

    dest = out_path(f"{clean_stem(src.name)}_cut", out_fmt)
    cmd = [ffmpeg_bin(), "-y", "-ss", start, "-i", str(src)]

    if duration:
        cmd += ["-t", duration]
    elif end:
        cmd += ["-to", end]

    audio_exts = {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".opus", ".wma"}
    is_audio = src.suffix.lower() in audio_exts or out_fmt in {e.lstrip(".") for e in audio_exts}

    if mode == "copy":
        cmd += ["-c", "copy"]
    elif is_audio:
        cmd += ["-vn"]
    else:
        # safer cut on keyframes for video
        cmd += ["-c:v", "libx264", "-c:a", "aac"]

    cmd.append(str(dest))
    code, _out, err = run_cmd(cmd)
    if code != 0 or not dest.exists():
        return jsonify({"error": err or "cut failed", "command": " ".join(cmd)}), 400
    return jsonify({"ok": True, "file": file_payload(dest), "command": " ".join(cmd)})


@app.post("/api/extract-audio")
def extract_audio():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    fmt = (request.form.get("format") or "mp3").lower().lstrip(".")
    bitrate = request.form.get("bitrate", "192k")
    dest = out_path(f"{clean_stem(src.name)}_audio", fmt)

    cmd = [ffmpeg_bin(), "-y", "-i", str(src), "-vn"]
    if fmt == "mp3":
        cmd += ["-c:a", "libmp3lame", "-b:a", bitrate]
    elif fmt == "wav":
        cmd += ["-c:a", "pcm_s16le"]
    elif fmt in {"aac", "m4a"}:
        cmd += ["-c:a", "aac", "-b:a", bitrate]
    elif fmt == "flac":
        cmd += ["-c:a", "flac"]
    elif fmt == "ogg":
        cmd += ["-c:a", "libvorbis", "-b:a", bitrate]
    else:
        return jsonify({"error": f"Unsupported format: {fmt}"}), 400

    cmd.append(str(dest))
    code, _out, err = run_cmd(cmd)
    if code != 0 or not dest.exists():
        return jsonify({"error": err or "extract failed", "command": " ".join(cmd)}), 400
    return jsonify({"ok": True, "file": file_payload(dest), "command": " ".join(cmd)})


@app.post("/api/mute")
def mute_video():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    dest = out_path(f"{clean_stem(src.name)}_muted", src.suffix.lstrip(".") or "mp4")
    cmd = [ffmpeg_bin(), "-y", "-i", str(src), "-c", "copy", "-an", str(dest)]
    code, _out, err = run_cmd(cmd)
    if code != 0 or not dest.exists():
        return jsonify({"error": err or "mute failed", "command": " ".join(cmd)}), 400
    return jsonify({"ok": True, "file": file_payload(dest), "command": " ".join(cmd)})


@app.post("/api/speed")
def change_speed():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        factor = float(request.form.get("factor", "2"))
    except ValueError:
        return jsonify({"error": "Invalid speed factor"}), 400
    if factor <= 0 or factor > 16:
        return jsonify({"error": "Speed factor must be between 0 and 16"}), 400

    media = request.form.get("media", "video")  # video | audio
    dest = out_path(f"{clean_stem(src.name)}_x{factor}", src.suffix.lstrip(".") or "mp4")

    # atempo only supports 0.5–2.0; chain filters for larger jumps
    def atempo_chain(f: float) -> str:
        parts = []
        remaining = f
        while remaining > 2.0:
            parts.append("atempo=2.0")
            remaining /= 2.0
        while remaining < 0.5:
            parts.append("atempo=0.5")
            remaining /= 0.5
        parts.append(f"atempo={remaining:.6f}")
        return ",".join(parts)

    cmd = [ffmpeg_bin(), "-y", "-i", str(src)]
    if media == "audio":
        cmd += ["-filter:a", atempo_chain(factor), str(dest)]
    else:
        cmd += [
            "-filter_complex",
            f"[0:v]setpts={1/factor}*PTS[v];[0:a]{atempo_chain(factor)}[a]",
            "-map",
            "[v]",
            "-map",
            "[a]",
            str(dest),
        ]

    code, _out, err = run_cmd(cmd)
    if code != 0 or not dest.exists():
        # retry video without audio
        if media == "video":
            cmd = [
                ffmpeg_bin(),
                "-y",
                "-i",
                str(src),
                "-filter:v",
                f"setpts={1/factor}*PTS",
                "-an",
                str(dest),
            ]
            code, _out, err = run_cmd(cmd)
        if code != 0 or not dest.exists():
            return jsonify({"error": err or "speed change failed", "command": " ".join(cmd)}), 400

    return jsonify({"ok": True, "file": file_payload(dest), "command": " ".join(cmd)})


@app.post("/api/volume")
def adjust_volume():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    volume = request.form.get("volume", "1.5").strip()
    dest = out_path(f"{clean_stem(src.name)}_vol", src.suffix.lstrip(".") or "mp3")
    cmd = [
        ffmpeg_bin(),
        "-y",
        "-i",
        str(src),
        "-filter:a",
        f"volume={volume}",
        str(dest),
    ]
    code, _out, err = run_cmd(cmd)
    if code != 0 or not dest.exists():
        return jsonify({"error": err or "volume adjust failed", "command": " ".join(cmd)}), 400
    return jsonify({"ok": True, "file": file_payload(dest), "command": " ".join(cmd)})


@app.post("/api/rotate")
def rotate_media():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    transform = request.form.get("transform", "90")  # 90 | 180 | 270 | hflip | vflip
    filters = {
        "90": "transpose=1",
        "180": "transpose=1,transpose=1",
        "270": "transpose=2",
        "hflip": "hflip",
        "vflip": "vflip",
    }
    if transform not in filters:
        return jsonify({"error": "Invalid transform"}), 400

    dest = out_path(f"{clean_stem(src.name)}_{transform}", src.suffix.lstrip(".") or "mp4")
    cmd = [
        ffmpeg_bin(),
        "-y",
        "-i",
        str(src),
        "-vf",
        filters[transform],
        "-c:a",
        "copy",
        str(dest),
    ]
    code, _out, err = run_cmd(cmd)
    if code != 0 or not dest.exists():
        return jsonify({"error": err or "rotate failed", "command": " ".join(cmd)}), 400
    return jsonify({"ok": True, "file": file_payload(dest), "command": " ".join(cmd)})


@app.post("/api/extract-frame")
def extract_frame():
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    timestamp = (request.form.get("timestamp") or "00:00:01").strip()
    fmt = (request.form.get("format") or "png").lower().lstrip(".")
    if fmt not in {"png", "jpg", "webp"}:
        return jsonify({"error": "format must be png, jpg, or webp"}), 400

    dest = out_path(f"{clean_stem(src.name)}_frame", fmt)
    cmd = [
        ffmpeg_bin(),
        "-y",
        "-ss",
        timestamp,
        "-i",
        str(src),
        "-frames:v",
        "1",
        str(dest),
    ]
    code, _out, err = run_cmd(cmd)
    if code != 0 or not dest.exists():
        return jsonify({"error": err or "frame extract failed", "command": " ".join(cmd)}), 400
    return jsonify({"ok": True, "file": file_payload(dest), "command": " ".join(cmd)})


@app.post("/api/raw")
def raw_ffmpeg():
    """Run a constrained custom ffmpeg invocation on an uploaded file.

    Placeholders: {input} and {output} — output extension comes from `format`.
    """
    missing = require_ffmpeg_ok()
    if missing:
        return jsonify(missing), 500
    try:
        src = save_upload(request.files.get("file"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    args = (request.form.get("args") or "").strip()
    out_fmt = (request.form.get("format") or "mp4").lower().lstrip(".")
    if not args:
        return jsonify({"error": "Provide ffmpeg args, e.g. -vf scale=640:-1"}), 400
    if any(tok in args for tok in (";", "&&", "|", "`", "$(", "\n")):
        return jsonify({"error": "Shell metacharacters are not allowed"}), 400

    dest = out_path(f"{clean_stem(src.name)}_custom", out_fmt)
    # Split respecting simple quotes
    tokens = re.findall(r'"[^"]*"|\'[^\']*\'|\S+', args)
    tokens = [t[1:-1] if len(t) >= 2 and t[0] in "\"'" and t[-1] == t[0] else t for t in tokens]
    tokens = [
        str(src) if t == "{input}" else str(dest) if t == "{output}" else t for t in tokens
    ]

    if "{input}" not in args and "-i" not in tokens:
        cmd = [ffmpeg_bin(), "-y", "-i", str(src), *tokens]
        if str(dest) not in cmd:
            cmd.append(str(dest))
    else:
        cmd = [ffmpeg_bin(), "-y", *tokens]
        if str(dest) not in cmd and "{output}" not in args:
            cmd.append(str(dest))

    code, _out, err = run_cmd(cmd, timeout=600)
    if code != 0 or not dest.exists():
        return jsonify({"error": err or "ffmpeg failed", "command": " ".join(cmd)}), 400
    return jsonify({"ok": True, "file": file_payload(dest), "command": " ".join(cmd)})


if __name__ == "__main__":
    print(f" * FFmpeg Lab PIN: {PIN}", flush=True)
    # The Werkzeug debugger allows running code from the browser, so it stays
    # off unless asked for (it must never be reachable through a tunnel).
    app.run(host="127.0.0.1", port=5055, debug=os.environ.get("FFLAB_DEBUG") == "1")
