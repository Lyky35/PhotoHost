"""On-demand thumbnail generation with an on-disk cache.

Photos  -> Pillow (EXIF orientation respected), cached as JPEG.
Videos  -> ffmpeg grabs a frame near the start, cached as JPEG.
Cache key = path + mtime + size, so changing a file regenerates its thumb.
"""

import hashlib
import subprocess
from pathlib import Path

from .config import DATA_DIR, THUMB_SIZE


def _cache_file(asset) -> Path:
    key = hashlib.sha1(
        f"{asset['rel_path']}|{asset['mtime']}|{asset['file_size']}".encode()
    ).hexdigest()[:24]
    return DATA_DIR / "thumbs" / key[:2] / f"{key}.jpg"


def _ffmpeg_thumb(src: Path, out: Path) -> bool:
    for ss in ("2", "0", "00:00:01"):
        try:
            r = subprocess.run(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-ss", ss, "-i", str(src),
                    "-frames:v", "1",
                    "-vf", f"scale='{THUMB_SIZE}:-2'",
                    "-y", str(out),
                ],
                capture_output=True, timeout=120,
            )
        except (subprocess.TimeoutExpired, OSError):
            return False
        if r.returncode == 0 and out.exists() and out.stat().st_size > 0:
            return True
    return False


def ensure_thumb(asset) -> Path | None:
    """Return the path to the asset's thumbnail, generating it if needed."""
    out = _cache_file(asset)
    if out.exists():
        return out

    src = Path(asset["path"])
    if not src.is_file():
        return None

    try:
        if asset["media_type"] == "photo":
            from PIL import Image, ImageOps

            out.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(src) as img:
                img = ImageOps.exif_transpose(img)
                img.thumbnail((THUMB_SIZE, THUMB_SIZE))
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                img.save(out, "JPEG", quality=82)
        else:
            out.parent.mkdir(parents=True, exist_ok=True)
            if not _ffmpeg_thumb(src, out):
                return None
    except Exception:
        return None

    return out if out.exists() else None