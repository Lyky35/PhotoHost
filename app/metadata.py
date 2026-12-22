"""On-demand media metadata.

Photos -> EXIF via Pillow (camera, lens, exposure, aperture, ISO, focal
length, GPS...). Videos -> ffprobe stream/format info (codec, resolution,
frame rate, bitrate, audio...). Results are cached in assets.meta_json.
"""

import json
import mimetypes
import subprocess
from pathlib import Path


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _rational(v):
    """EXIF rationals arrive as (num, den) tuples."""
    if isinstance(v, (tuple, list)) and len(v) == 2:
        num, den = _f(v[0]), _f(v[1])
        return num / den if den else None
    return _f(v)


def _fmt_size(n):
    if n is None:
        return None
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def _fmt_duration(sec):
    if not sec:
        return None
    sec = int(float(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _fmt_exposure(v):
    f = _f(v)
    if f is None or f <= 0:
        return None
    if f >= 1:
        return f"{f:g} s"
    return f"1/{round(1 / f)} s"


def _fmt_aperture(v):
    f = _f(v)
    return f"f/{f:g}" if f else None


def _gps_items(gps_ifd):
    if not gps_ifd:
        return []

    def dms(vals):
        try:
            d, m, s = _f(vals[0]), _f(vals[1]), _f(vals[2])
            if d is None or m is None or s is None:
                return None
            return d + m / 60 + s / 3600
        except (TypeError, IndexError):
            return None

    lat, lon = dms(gps_ifd.get(2)), dms(gps_ifd.get(4))
    if lat is None or lon is None:
        return []
    if str(gps_ifd.get(1) or "N").upper().startswith("S"):
        lat = -lat
    if str(gps_ifd.get(3) or "E").upper().startswith("W"):
        lon = -lon
    items = [("Latitude", f"{lat:.5f}°"), ("Longitude", f"{lon:.5f}°")]
    alt = _rational(gps_ifd.get(6))
    if alt is not None:
        if str(gps_ifd.get(5) or "0") == "1":
            alt = -alt
        items.append(("Altitude", f"{alt:.0f} m"))
    return items


def _ifd_or_empty(exif, tag):
    try:
        return exif.get_ifd(tag)
    except Exception:
        return {}


def _exif_groups(path: Path):
    try:
        from PIL import Image

        with Image.open(path) as img:
            exif = img.getexif()
            try:
                sub = exif.get_ifd(0x8769)  # Exif sub-IFD
            except Exception:
                sub = {}
    except Exception:
        return []

    camera = [
        ("Make", exif.get(271)),
        ("Model", exif.get(272)),
        ("Lens", sub.get(42036) or exif.get(42036)),
        ("Software", exif.get(305)),
    ]
    iso = sub.get(34855) or exif.get(34855)
    focal = _rational(sub.get(37386) or exif.get(37386))
    exposure = [
        ("Exposure", _fmt_exposure(_rational(sub.get(33434) or exif.get(33434)))),
        ("Aperture", _fmt_aperture(_rational(sub.get(33437) or exif.get(33437)))),
        ("ISO", f"{int(iso)}" if iso else None),
        ("Focal length", f"{focal:g} mm" if focal else None),
        ("35 mm equiv.", f"{sub.get(41989)} mm" if sub.get(41989) else None),
    ]

    groups = [
        {"group": "Camera", "items": camera},
        {"group": "Exposure", "items": exposure},
        {"group": "GPS", "items": _gps_items(_ifd_or_empty(exif, 34853))},
    ]
    return [g for g in groups if g["items"]]


def _video_groups(path: Path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_format", "-show_streams",
             "-of", "json", str(path)],
            capture_output=True, timeout=60, check=True,
        )
        data = json.loads(out.stdout)
    except Exception:
        return []

    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    a = next((s for s in streams if s.get("codec_type") == "audio"), {})

    fps = None
    rr = v.get("r_frame_rate") or ""
    if "/" in rr:
        n, d = rr.split("/")
        if _f(d):
            fps = _f(n) / _f(d)
    elif rr:
        fps = _f(rr)

    bitrate = _f(fmt.get("bit_rate"))
    items = [
        ("Video codec", v.get("codec_name")),
        ("Resolution", f'{v.get("width")}×{v.get("height")}' if v.get("width") else None),
        ("Frame rate", f"{fps:.3g} fps" if fps else None),
        ("Duration", _fmt_duration(fmt.get("duration"))),
        ("Bitrate", f"{bitrate / 1000:.0f} kb/s" if bitrate else None),
        ("Container", fmt.get("format_name")),
    ]
    if a.get("codec_name"):
        items.append((
            "Audio",
            f'{a["codec_name"]} · {a.get("channels", "?")} ch · '
            f'{a.get("sample_rate", "?")} Hz',
        ))
    return [{"group": "Video stream", "items": items}]


def _raw_groups(path: Path):
    """EXIF from RAW containers (NEF/CR2/ARW/DNG/...) via exifread."""
    try:
        import exifread
    except ImportError:
        return []
    try:
        with open(path, "rb") as fh:
            tags = exifread.process_file(fh, details=False)
    except Exception:
        return []

    def num(tag):
        v = tags.get(tag)
        if v is None:
            return None
        s = str(v).strip()
        if "/" in s:  # Ratio, e.g. "1/60"
            try:
                n, d = s.split("/", 1)
                n, d = float(n), float(d)
                return n / d if d else None
            except ValueError:
                return None
        try:
            return float(s)
        except ValueError:
            return None

    def gps(tag):
        v = tags.get(tag)
        if not v:
            return None
        try:
            return sum(float(x.num) / float(x.den) for x in v.values) / 3.0
        except Exception:
            return None

    lat, lon = gps("GPS GPSLatitude"), gps("GPS GPSLongitude")
    if lat is not None and str(tags.get("GPS GPSLatitudeRef") or "N").upper().startswith("S"):
        lat = -lat
    if lon is not None and str(tags.get("GPS GPSLongitudeRef") or "E").upper().startswith("W"):
        lon = -lon

    camera = [
        ("Make", str(tags.get("Image Make") or "").strip()),
        ("Model", str(tags.get("Image Model") or "").strip()),
        ("Software", str(tags.get("Image Software") or "").strip()),
    ]
    exposure = [
        ("Exposure", _fmt_exposure(num("EXIF ExposureTime"))),
        ("Aperture", _fmt_aperture(num("EXIF FNumber"))),
        ("ISO", f"{num('EXIF ISOSpeedRatings'):.0f}" if num("EXIF ISOSpeedRatings") else None),
        ("Focal length", f"{num('EXIF FocalLength'):g} mm" if num("EXIF FocalLength") else None),
    ]
    gps_items = []
    if lat is not None and lon is not None:
        gps_items = [("Latitude", f"{lat:.5f}°"), ("Longitude", f"{lon:.5f}°")]
    groups = [
        {"group": "Camera", "items": camera},
        {"group": "Exposure", "items": exposure},
        {"group": "GPS", "items": gps_items},
    ]
    return [g for g in groups if g["items"]]


def metadata_for(asset) -> list:
    """Return [{group, items:[[label, value], ...]}, ...] for an asset row."""
    path = Path(asset["path"])
    type_label = {"video": "Video", "raw": "RAW"}.get(asset["media_type"], "Photo")
    groups = [{
        "group": "File",
        "items": [
            ("Name", path.name),
            ("Path", asset["rel_path"]),
            ("Type", type_label),
            ("Taken at", asset["taken_at"]),
            ("Dimensions",
             f'{asset["width"]}×{asset["height"]}' if asset["width"] else None),
            ("Size", _fmt_size(asset["file_size"])),
            ("MIME", asset["mime"] or mimetypes.guess_type(str(path))[0]),
        ],
    }]
    if asset["media_type"] == "video":
        groups += _video_groups(path)
    elif asset["media_type"] == "raw":
        groups += _raw_groups(path)
    else:
        groups += _exif_groups(path)

    for g in groups:
        g["items"] = [i for i in g["items"] if i[1] not in (None, "")]
    return [g for g in groups if g["items"]]