# 📸 PhotoHost

[![Build & publish image](https://github.com/Lyky35/PhotoHost/actions/workflows/docker.yml/badge.svg)](https://github.com/Lyky35/PhotoHost/actions/workflows/docker.yml)

A simple, self-hosted photo & video server for your personal library.

Drop your photos and videos into a folder, point PhotoHost at it, and browse
everything **by date** — year → month → media grid — with photos and videos
side by side. Deliberately small: one container, one SQLite file, no cloud,
no accounts except yours.

## Features

- 🔐 **Simple login** — first run asks you to create an account; the password
  is stored salted + hashed (PBKDF2-SHA256) in SQLite.
- 🗓️ **Date-based browsing** — home page shows one tile per **year** (with a
  representative thumbnail and item counts); click a year to see its
  **months**, click a month for the photo/video grid.
- 🖼️ **Photos & videos** — JPEG/PNG/GIF/WebP/BMP/TIFF (+HEIC if decodable)
  and MP4/MOV/MKV/AVI/WebM… Videos get an in-browser player with duration
  badges; thumbnails are generated on the fly (Pillow for photos, ffmpeg for
  video frames) and cached.
- ⓘ **Metadata on demand** — every photo/video card (and the viewer) has a
  metadata button: EXIF (camera, lens, exposure, aperture, ISO, focal length,
  GPS…) for photos, stream info (codec, resolution, frame rate, bitrate,
  audio) for videos. Extracted on first request and cached in SQLite.
- 🧭 **Viewer** — full-size media with ←/→ keyboard navigation that walks the
  whole timeline: at the oldest item of a month it continues into the previous
  month (and year), at the newest into the next one — stopping at the library's
  oldest/newest item. Download button, breadcrumb back to the grid.
- ⛶ **Fullscreen lightbox** — scroll wheel (or double-click) to zoom, drag to
  pan while zoomed, ‹ › buttons and arrow keys to step through the grid, and a
  ▶ slideshow that spends 5 seconds per image.
- 🐘 **RAW support** — NEF, CR2, CR3, ARW, DNG, RAF, ORF, RW2, PEF, X3F and
  friends are indexed as photos: thumbnails and full-screen views are decoded
  server-side (libraw via `rawpy`) and cached; the ⬇ button still downloads
  the original RAW file. EXIF date/camera are read from the RAW container.
- 🖼️ **TIFF & HEIC too** — formats browsers cannot render are converted to
  JPEG on the fly (and cached) for thumbnails and full-screen viewing, while
  downloads keep the original file. Embedded ICC profiles (Adobe RGB,
  Display P3, CMYK…) are converted to sRGB so colors look right everywhere.
- 🔀 **Browse modes** — a global switch on the home page: **📅 Date** (year →
  month), **📁 Folder** (folder tiles → everything inside, recursively) or
  **📷 Camera** (one tile per EXIF camera → its photos across all dates).
- 🗄️ **SQLite for everything** — users, the asset index and scan state live in
  a single `phothost.db`; thumbnails and the session secret live next to it.
- 🐳 **Docker** — one image, two volumes (`data/` + your library, mounted
  read-only).
- ⏱️ **Smart dates** — EXIF `DateTimeOriginal` when present, file modification
  time otherwise. Incremental rescans skip unchanged files; a **⟳ Rescan**
  button (and a background scan on startup) keeps the index fresh.

## Quick start (Docker)

Pull the prebuilt image from the GitHub Container Registry — no clone, no build:

```bash
mkdir -p data library
# cp -r /path/to/your/photos/* library/

docker run -d --name phothost --restart unless-stopped \
  -p 8000:8000 \
  -v "$PWD/data:/data" \
  -v "$PWD/library:/library:ro" \
  ghcr.io/lyky35/photohost:latest
```

Open <http://localhost:8000>, create your account on the setup page, and wait
for the first scan to finish (the ⏳ badge in the corner disappears when the
library is indexed).

Updating later:

```bash
docker pull ghcr.io/lyky35/photohost:latest
docker stop phothost && docker rm phothost
docker run -d --name phothost --restart unless-stopped \
  -p 8000:8000 -v "$PWD/data:/data" -v "$PWD/library:/library:ro" \
  ghcr.io/lyky35/photohost:latest
```

Prefer to build from source (or hack on it)? `git clone` the repo and use
`docker compose up -d --build` — or see the [DEPLOY.md](DEPLOY.md) guide for
running it on another machine with your library on a share/ZFS dataset.

### Configuration

Everything is env-driven (see `docker-compose.yml`):

| Variable        | Default      | Description                              |
|-----------------|--------------|------------------------------------------|
| `PH_PORT`       | `8000`       | Host port to publish                    |
| `PH_LIBRARY`    | `./library`  | Host folder mounted as the photo library|
| `PH_THUMB_SIZE` | `420`        | Thumbnail longest edge (px)             |
| `PH_PER_PAGE`   | `60`         | Media grid items per page               |

Volumes inside the container:

| Mount      | Purpose                                             |
|------------|-----------------------------------------------------|
| `/data`    | SQLite DB, thumbnails, session secret (**keep it**) |
| `/library` | Your photos/videos, mounted **read-only**          |

Backups = copy the `data/` folder (and of course your library).

## Running without Docker

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
# ffmpeg must be on PATH for video thumbnails/durations

PH_LIBRARY=/path/to/photos python -m app
```

## How it works

```
PhotoHost/
├── app/
│   ├── __main__.py   # entry point (waitress)
│   ├── server.py     # Flask routes: auth, year/month/browse, media
│   ├── scanner.py    # library walker → SQLite asset index
│   ├── thumbs.py     # on-demand thumbnails (Pillow / ffmpeg)
│   ├── auth.py       # PBKDF2 password hashing
│   ├── db.py         # SQLite schema + helpers
│   ├── config.py     # env config
│   ├── templates/    # Jinja2 pages (login, years, months, viewer…)
│   └── static/       # CSS + a sprinkle of JS
├── Dockerfile
├── docker-compose.yml
└── requirements.txt
```

- The scanner walks the library, reads EXIF dates (falling back to file
  mtime), probes video durations with `ffprobe`, and upserts everything into
  the `assets` table. Removed files are pruned on the next scan.
- Thumbnails are generated lazily on first request and cached under
  `data/thumbs/`, keyed by path+mtime+size, so edits regenerate automatically.
- Originals are streamed with HTTP range support (`send_file(...,
  conditional=True)`), so video seeking works.

## Notes & limits

- Single-user oriented: create one account on first run. (The schema supports
  more, the UI is intentionally minimal.)
- HEIC/HEIF previews need `pillow-heif` (installed by default); browsers
  can't display HEIC natively, so the viewer offers a download instead.
- No dedup, no face recognition, no map — it does one thing: your memories,
  by the day they happened.

## Security & vulnerability status

Audited 2026-12-21 with **trivy** (container image + OS packages) and
**pip-audit** (PyPI dependencies) against base image `python:3.13-slim-trixie`.

- **Python deps**: all current. The one open advisory is Pillow
  CVE-2026-137940 (SIGFPE in `ImageMath` integer divide/modulo on crafted
  mode-I TIFFs). No fixed release exists yet, and PhotoHost never calls
  `ImageMath` — it only reads EXIF and resizes — so it is not reachable.
- **OS packages**: the remaining advisories are Debian-unfixed 2026 CVEs in
  base libraries (libxml2, libsqlite3, expat, util-linux, krb5, mbedtls…).
  None of them sit on a code path this app uses: no XML parsing, no TLS
  server, no mount/login tooling; the SQLite ones only ever touch
  PhotoHost's own index database, never untrusted input.
- `CVE-2025-47273` (setuptools) is in `.trivyignore`: it appears only in
  pip's bundled SBOM; the code is not present in the image.
- The media library is mounted **read-only**; originals are streamed from it
  and never modified. TLS termination is out of scope — put this behind a
  reverse proxy if you expose it beyond localhost/LAN.

Keep the image fresh: pull the latest build periodically
(`docker pull ghcr.io/lyky35/photohost:latest`) to pick up new base packages
and dependency fixes.

## License

MIT — see [LICENSE](LICENSE).