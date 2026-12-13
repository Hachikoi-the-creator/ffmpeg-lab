# FFmpeg Lab

A local Flask web app for converting and editing media with [FFmpeg](https://ffmpeg.org/). Drop a file in the browser, pick an operation, download the result — every job also shows the exact `ffmpeg` / `ffprobe` command that ran.

Nothing is uploaded to the cloud. The server binds to `127.0.0.1` only; files stay in `uploads/` and `outputs/` on your machine.

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.x-000000?logo=flask&logoColor=white)
![FFmpeg](https://img.shields.io/badge/FFmpeg-required-007808?logo=ffmpeg&logoColor=white)

## Why this exists

FFmpeg can do almost anything with media, but the CLI is dense. FFmpeg Lab is a thin UI over common workflows so you can:

- Convert formats without memorizing codecs and flags
- Trim audio/video with start / duration / end times
- Inspect streams before deciding how to encode
- Learn by reading the real command after each run
- Experiment with custom args when presets are not enough

## Requirements

| Dependency | Notes |
|---|---|
| **Python 3.10+** | App runtime |
| **ffmpeg** + **ffprobe** | Must be on your `PATH` |
| Modern browser | UI only |

Check your install:

```bash
ffmpeg -version
ffprobe -version
```

On Arch / CachyOS: `sudo pacman -S ffmpeg`  
On Debian / Ubuntu: `sudo apt install ffmpeg`  
On macOS (Homebrew): `brew install ffmpeg`

## Quick start

```bash
git clone https://github.com/Hachikoi-the-creator/ffmpeg-lab.git
cd ffmpeg-lab
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open **http://127.0.0.1:5055**

On startup the terminal prints the **PIN** (e.g. ` * FFmpeg Lab PIN: 482913`). Every device needs it once; logins last 30 days.

- The PIN is 6 random digits, generated on first run and kept in `.pin` (gitignored). Delete `.pin` and restart for a new one, or set `FFLAB_PIN=...` to choose your own.
- 5 wrong PINs lock the login for 5 minutes.
- The Werkzeug debugger is off; set `FFLAB_DEBUG=1` only for local development, never behind a tunnel.

Stop the server with `Ctrl+C`. Uploaded and generated files are gitignored; delete `uploads/` and `outputs/` anytime to reclaim disk space.

## Capabilities

### Probe (ffprobe)

Inspect any media file before converting.

- Full JSON: format, duration, bitrate, tags
- Per-stream details: codec, resolution, sample rate, channels, pixel format
- Useful to decide copy vs re-encode, or which audio track to keep

### Image conversion

Convert and optionally resize still images.

| | |
|---|---|
| **Inputs** | PNG, JPG, WebP, GIF, BMP, TIFF, and other FFmpeg-readable images |
| **Outputs** | `jpg`, `png`, `webp`, `bmp`, `gif`, `avif` |
| **Options** | Quality (`-q:v`, 1 = best … 31 = worst for JPEG/WebP), width, height (one side can stay auto) |

Common uses: PNG → JPG, WebP → JPG, downscale for the web, swap to WebP/AVIF.

### Audio conversion

Re-encode audio (or pull audio out of a video and re-encode).

| | |
|---|---|
| **Outputs** | `mp3`, `wav`, `flac`, `aac`, `m4a`, `ogg`, `opus`, `wma` |
| **Options** | Bitrate (128k–320k where relevant), sample rate, channels (mono/stereo) |

Codecs used under the hood include `libmp3lame`, `aac`, `flac`, `pcm_s16le`, `libvorbis`, `libopus`.

### Video conversion

Transcode video containers and bake GIFs.

| | |
|---|---|
| **Outputs** | `mp4`, `webm`, `mkv`, `mov`, `avi`, `gif` |
| **Options** | CRF, x264 preset, scale (`1280:-1`), keep or strip audio |
| **GIF** | Palette-based (`palettegen` / `paletteuse`), fps + width controls |

MP4 uses `libx264` + AAC; WebM uses `libvpx-vp9` + Opus.

### Cut / trim

Slice audio or video by time.

| Option | Description |
|---|---|
| **Start** | e.g. `00:00:05` or `12.5` |
| **Duration** | Length of the clip (optional) |
| **End** | Absolute end time (optional; use duration *or* end) |
| **Mode: stream copy** | Fast (`-c copy`); cuts near keyframes |
| **Mode: re-encode** | Accurate frame cuts; audio-only files skip video codecs |

Output format can match the input or be set explicitly.

### Handy tools

| Tool | What it does |
|---|---|
| **Extract audio** | Pull soundtrack from video → mp3 / wav / flac / aac / m4a |
| **Mute video** | Strip audio track (`-an`), stream copy when possible |
| **Change speed** | Speed up / slow down (0.1×–16×); chains `atempo` for large factors |
| **Adjust volume** | Multiply loudness (e.g. `0.5` quieter, `2` louder) |
| **Rotate / flip** | 90° / 180° / 270°, horizontal or vertical flip |
| **Extract frame** | Grab a still at a timestamp → png / jpg / webp |

### Raw FFmpeg args

For power users: pass extra args after the input (or use `{input}` / `{output}` placeholders).

- Shell metacharacters (`;`, `&&`, `|`, backticks, `$()`) are blocked
- Example: `-vf scale=640:-1 -c:a copy`
- Set the output extension so the download has the right type

## API overview

All processing endpoints accept `multipart/form-data` with a `file` field. Successful responses include `ok`, `command`, and usually `file: { name, url, size }`.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/` | Web UI |
| `GET` | `/api/health` | FFmpeg version / availability |
| `POST` | `/api/probe` | Media probe JSON |
| `POST` | `/api/convert-image` | Image convert / resize |
| `POST` | `/api/convert-audio` | Audio re-encode |
| `POST` | `/api/convert-video` | Video / GIF convert |
| `POST` | `/api/cut` | Trim by time |
| `POST` | `/api/extract-audio` | Audio from video |
| `POST` | `/api/mute` | Remove audio |
| `POST` | `/api/speed` | Change playback speed |
| `POST` | `/api/volume` | Volume filter |
| `POST` | `/api/rotate` | Rotate / flip |
| `POST` | `/api/extract-frame` | Single frame still |
| `POST` | `/api/raw` | Custom args |
| `GET` | `/outputs/<name>` | Download a result |

Upload size limit: **512 MB** (configurable in `app.py`).

## Project layout

```
ffmpeg-lab/
├── app.py              # Flask app + FFmpeg wrappers
├── requirements.txt    # flask, werkzeug
├── templates/
│   └── index.html      # UI panels
├── static/
│   ├── style.css
│   └── app.js
├── uploads/            # incoming files (gitignored)
└── outputs/            # conversion results (gitignored)
```

## Privacy & safety

- Listens on **localhost only** (`127.0.0.1:5055`)
- No accounts, analytics, or remote uploads
- Filenames are sanitized; output names get random prefixes
- Raw mode rejects shell injection patterns — still only run this on a trusted machine with trusted files
- Do not expose the port to the internet without auth and hardening

## Tips

1. **Probe first** when a convert fails — missing audio streams or odd pixel formats show up there.
2. Prefer **stream copy** for rough trims; switch to **re-encode** when the cut must be exact.
3. For JPEG/WebP, start with quality `2`–`5`; raise the number only if files are too large.
4. Video CRF ~`18`–`23` is a solid quality/size range for x264.
5. Keep an eye on `uploads/` and `outputs/` — they grow as you experiment.

## License

MIT — use it, fork it, break media with it.
