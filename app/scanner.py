"""Library scanner.

Walks the library folder, indexes photos and videos into SQLite and keeps
the index in sync (files added/removed/changed). Dates come from EXIF when
available, falling back to the file's modification time.
"""

import json
import os
import subprocess
import threading
from datetime import datetime
from pathlib import Path

from . import db, logs
from .config import LIBRARY_DIR

PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".3gp", ".mts", ".m2ts"}
# RAW camera files: decoded server-side (rawpy/libraw) into JPEG previews.
RAW_EXTS = {
    ".nef", ".cr2", ".cr3", ".arw", ".srf", ".slr", ".dng", ".raf", ".orf",
    ".rw2", ".rwl", ".pef", ".sr2", ".x3f", ".3fr", ".erf", ".mos", ".iiq",
    ".r3d",
}
# Extra formats handled only if pillow-heif is installed.
HEIF_EXTS = {".heic", ".heif"}

# Folders that never contain user media (synology/thumbs/etc.)
SKIP_DIRS = {"@eaDir", "#recycle", ".thumbnails", "lost+found"}

try:  # optional HEIC support
    import pillow_heif

    pillow_heif.register_heif_opener()
    PHOTO_EXTS |= HEIF_EXTS
except ImportError:  # pragma: no cover
    pass

_scan_lock = threading.Lock()


def _parse_exif_dt(value):
    if not value:
        return None
    s = str(value).strip("\x00 ").strip()
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _exif_datetime(img) -> datetime | None:
    try:
        exif = img.getexif()
    except Exception:
        return None
    candidates = []
    try:
        sub = exif.get_ifd(0x8769)  # Exif sub-IFD holds the "original" dates
        candidates.extend([sub.get(36867), sub.get(36868)])
    except Exception:
        pass
    candidates.append(exif.get(306))  # IFD0 DateTime
    for c in candidates:
        dt = _parse_exif_dt(c)
        if dt:
            return dt
    return None


def _exif_camera(img) -> str | None:
    """Camera make + model from IFD0, or None."""
    try:
        exif = img.getexif()
    except Exception:
        return None
    make = str(exif.get(271) or "").strip()
    model = str(exif.get(272) or "").strip()
    return f"{make} {model}".strip() or None


def _photo_taken_at(path: Path, mtime: float) -> tuple[datetime, int | None, int | None, str | None]:
    """Return (taken_at, width, height, camera) for a photo."""
    try:
        from PIL import Image

        with Image.open(path) as img:
            width, height = img.size
            dt = _exif_datetime(img)
            camera = _exif_camera(img)
            if dt:
                return dt, width, height, camera
            return datetime.fromtimestamp(mtime), width, height, camera
    except Exception:
        # Unreadable/unsupported format: fall back to file time.
        return datetime.fromtimestamp(mtime), None, None, None


def _raw_taken_at(path: Path, mtime: float) -> tuple[datetime, int | None, int | None, str | None]:
    """Date/camera for a RAW file (EXIF via exifread), size via libraw."""
    dt = camera = None
    width = height = None
    try:
        import exifread

        with open(path, "rb") as fh:
            tags = exifread.process_file(fh, details=False)
        raw_dt = tags.get("EXIF DateTimeOriginal") or tags.get("Image DateTime")
        if raw_dt:
            dt = _parse_exif_dt(str(raw_dt))
        make = str(tags.get("Image Make") or "").strip()
        model = str(tags.get("Image Model") or "").strip()
        camera = f"{make} {model}".strip() or None
    except Exception:
        pass
    if dt is None:
        dt = datetime.fromtimestamp(mtime)
    try:
        import rawpy

        with rawpy.imread(str(path)) as r:
            width, height = r.sizes.width, r.sizes.height
    except Exception:
        pass
    return dt, width, height, camera


def _video_duration(path: Path) -> float | None:
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "json", str(path),
            ],
            capture_output=True, timeout=60, check=True,
        )
        return float(json.loads(out.stdout)["format"]["duration"])
    except Exception:
        return None


def _taken_at(path: Path, media_type: str, mtime: float):
    if media_type == "photo":
        return _photo_taken_at(path, mtime)
    if media_type == "raw":
        return _raw_taken_at(path, mtime)
    return datetime.fromtimestamp(mtime), None, None, None


def scan() -> dict:
    """Full incremental scan of the library. Returns {added, updated, removed}."""
    if not _scan_lock.acquire(blocking=False):
        return {"skipped": True}
    conn = db.connect()
    stats = {"added": 0, "updated": 0, "removed": 0}
    try:
        db.meta_set(conn, "scan_state", "running")
        db.meta_set(conn, "scan_started_at", datetime.now().isoformat(sep=" ", timespec="seconds"))

        existing = {
            row["path"]: (row["mtime"], row["file_size"])
            for row in conn.execute("SELECT path, mtime, file_size FROM assets")
        }
        seen = set()

        for dirpath, dirnames, filenames in os.walk(LIBRARY_DIR):
            dirnames[:] = [
                d for d in dirnames
                if not d.startswith(".") and d not in SKIP_DIRS
            ]
            for name in filenames:
                if name.startswith("."):
                    continue
                p = Path(dirpath) / name
                ext = p.suffix.lower()
                if ext in PHOTO_EXTS:
                    media_type = "photo"
                elif ext in VIDEO_EXTS:
                    media_type = "video"
                elif ext in RAW_EXTS:
                    media_type = "raw"
                else:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                spath = str(p)
                seen.add(spath)

                prev = existing.get(spath)
                if prev and prev[0] == st.st_mtime and prev[1] == st.st_size:
                    continue  # unchanged since last scan

                taken, width, height, camera = _taken_at(p, media_type, st.st_mtime)
                duration = _video_duration(p) if media_type == "video" else None
                conn.execute(
                    """
                    INSERT INTO assets(path, rel_path, media_type, mime, taken_at,
                                       year, month, width, height, duration, camera,
                                       file_size, mtime, scanned_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
                    ON CONFLICT(path) DO UPDATE SET
                        rel_path=excluded.rel_path, media_type=excluded.media_type,
                        mime=excluded.mime, taken_at=excluded.taken_at,
                        year=excluded.year, month=excluded.month,
                        width=excluded.width, height=excluded.height,
                        duration=excluded.duration, camera=excluded.camera,
                        file_size=excluded.file_size,
                        mtime=excluded.mtime, meta_json=NULL,
                        scanned_at=excluded.scanned_at
                    """,
                    (
                        spath,
                        str(p.relative_to(LIBRARY_DIR)),
                        media_type,
                        None,
                        taken.isoformat(sep=" ", timespec="seconds"),
                        taken.year, taken.month,
                        width, height, duration, camera,
                        st.st_size, st.st_mtime,
                    ),
                )
                if prev:
                    stats["updated"] += 1
                else:
                    stats["added"] += 1

        # Drop assets whose files disappeared.
        missing = [path for path in existing if path not in seen]
        for i in range(0, len(missing), 500):
            conn.execute(
                "DELETE FROM assets WHERE path IN (%s)"
                % ",".join("?" * len(missing[i:i + 500])),
                missing[i:i + 500],
            )
        stats["removed"] = len(missing)

        conn.commit()
        db.meta_set(
            conn, "scan_finished_at",
            datetime.now().isoformat(sep=" ", timespec="seconds"),
        )
        db.meta_set(conn, "scan_state", "idle")
        return stats
    except Exception as exc:  # keep the app alive; surface state in /api/status
        logs.log_line(f"SCAN ERROR {exc}")
        try:
            db.meta_set(conn, "scan_state", f"error: {exc}")
        except Exception:
            pass
        return {"error": str(exc)}
    finally:
        conn.close()
        _scan_lock.release()


def scan_async() -> bool:
    """Kick off a scan in the background. False if one is already running."""
    if _scan_lock.locked():
        return False
    threading.Thread(target=scan, daemon=True).start()
    return True