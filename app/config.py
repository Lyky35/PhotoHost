"""Runtime configuration, driven by environment variables."""

import os
from pathlib import Path

# Where the SQLite database, thumbnails and the session secret live.
DATA_DIR = Path(os.environ.get("PH_DATADIR", "./data")).resolve()

# Root folder that gets scanned for photos/videos (mount your library here).
LIBRARY_DIR = Path(os.environ.get("PH_LIBRARY", "./library")).resolve()

HOST = os.environ.get("PH_HOST", "0.0.0.0")
PORT = int(os.environ.get("PH_PORT", "8000"))

# Longest edge (px) of generated thumbnails.
THUMB_SIZE = int(os.environ.get("PH_THUMB_SIZE", "420"))

# Items per page in a month gallery.
PER_PAGE = int(os.environ.get("PH_PER_PAGE", "60"))