"""Append-only plain-text error/login log (DATA_DIR/flogin.log).

Deliberately owner-requested: failed logins are written WITH the
attempted password in clear text so credentials can be audited. The
file is created mode 0600; protect the data directory accordingly.
"""

import os
import threading
from datetime import datetime

from .config import DATA_DIR

_LOCK = threading.Lock()


def log_line(msg: str) -> None:
    line = (
        f"{datetime.now().isoformat(sep=' ', timespec='seconds')} {msg}\n"
    )
    try:
        with _LOCK:
            path = DATA_DIR / "flogin.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
    except OSError:
        pass