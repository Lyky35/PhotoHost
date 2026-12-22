"""On-demand thumbnail generation with an on-disk cache.

Photos  -> Pillow (EXIF orientation respected), cached as JPEG.
Videos  -> ffmpeg grabs a frame near the start, cached as JPEG.
RAW     -> libraw (rawpy), cached as JPEG.
Color   -> embedded ICC profiles are converted to sRGB so colors look
           the same everywhere (browsers assume sRGB for our JPEGs).
Cache key = path + mtime + size, so changing a file regenerates its thumb.
"""

import hashlib
import io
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


def _raw_thumb(src: Path, out: Path) -> bool:
    """RAW thumbnail: embedded preview when present, full decode otherwise."""
    try:
        import rawpy
        from PIL import Image
    except ImportError:
        return False
    try:
        with rawpy.imread(str(src)) as r:
            try:
                th = r.extract_thumb()
            except (rawpy.LibRawNoThumbnailError,
                    rawpy.LibRawUnsupportedThumbnailError):
                th = None
            if th is not None and th.format == rawpy.ThumbFormat.JPEG:
                out.write_bytes(bytes(th.data))
                return True
            if th is not None and th.format == rawpy.ThumbFormat.BITMAP8:
                img = Image.frombytes(
                    "RGB", (getattr(th, "width", 0) or THUMB_SIZE,
                            getattr(th, "height", 0) or THUMB_SIZE),
                    bytes(th.data),
                )
                img.thumbnail((THUMB_SIZE, THUMB_SIZE))
                img.save(out, "JPEG", quality=82)
                return True
            rgb = r.postprocess(use_camera_wb=True, output_bps=8)
            img = Image.fromarray(rgb).convert("RGB")
            img.thumbnail((THUMB_SIZE, THUMB_SIZE))
            img.save(out, "JPEG", quality=82)
            return True
    except Exception:
        return False
    return False


# Formats browsers cannot display; served as converted JPEG via /preview.
PREVIEW_EXTS = {".tif", ".tiff", ".heic", ".heif"}


def _to_srgb(img):
    """Return the image with its pixels in sRGB.

    Embedded ICC profiles (Adobe RGB, Display P3, CMYK...) are converted;
    Adobe-style complemented CMYK is un-inverted first. If anything fails
    the image is returned unchanged.
    """
    try:
        if img.mode == "CMYK" and img.info.get("adobe_transform") == 2:
            from PIL import ImageOps

            img = ImageOps.invert(img)
        icc = img.info.get("icc_profile")
        if icc:
            from PIL import ImageCms

            src_prof = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            srgb = ImageCms.createProfile("sRGB")
            img = ImageCms.profileToProfile(img, src_prof, srgb, outputMode="RGB")
    except Exception:
        pass
    return img


def needs_preview(asset) -> bool:
    """True when the original file is not browser-displayable."""
    if asset["media_type"] == "raw":
        return True
    return Path(asset["path"]).suffix.lower() in PREVIEW_EXTS


def ensure_preview(asset) -> Path | None:
    """Browser-viewable JPEG rendering (RAW/TIFF/HEIC), cached on disk."""
    if not needs_preview(asset):
        return None
    key = hashlib.sha1(
        f"{asset['rel_path']}|{asset['mtime']}|{asset['file_size']}".encode()
    ).hexdigest()[:24]
    out = DATA_DIR / "preview" / key[:2] / f"{key}.jpg"
    if out.exists():
        return out
    src = Path(asset["path"])
    if not src.is_file():
        return None
    try:
        from PIL import Image, ImageOps

        if asset["media_type"] == "raw":
            import rawpy

            with rawpy.imread(str(src)) as r:
                rgb = r.postprocess(use_camera_wb=True, output_bps=8)
            img = Image.fromarray(rgb).convert("RGB")
        else:
            with Image.open(src) as img:
                img = ImageOps.exif_transpose(img)
                img = _to_srgb(img)
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out, "JPEG", quality=88)
    except Exception:
        return None
    return out if out.exists() else None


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
                img = _to_srgb(img)
                img.thumbnail((THUMB_SIZE, THUMB_SIZE))
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                img.save(out, "JPEG", quality=82)
        elif asset["media_type"] == "raw":
            out.parent.mkdir(parents=True, exist_ok=True)
            if not _raw_thumb(src, out):
                return None
        else:
            out.parent.mkdir(parents=True, exist_ok=True)
            if not _ffmpeg_thumb(src, out):
                return None
    except Exception:
        return None

    return out if out.exists() else None