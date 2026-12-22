"""Flask app: auth, date-based browsing (year -> month), media serving."""

import json
import mimetypes
import os
import secrets
import time
from datetime import datetime
from functools import wraps
from math import ceil
from pathlib import Path

from flask import (Flask, abort, jsonify, redirect, render_template,
                   request, session, url_for, send_file)

from . import auth, db, logs, metadata, scanner, thumbs
from .config import PER_PAGE


def create_app() -> Flask:
    app = Flask(__name__)
    app.secret_key = db.get_secret_key()
    db.init_db()

    # Hardened session cookie: HttpOnly + SameSite always; Secure by default
    # (the public deployment runs behind TLS). Plain-HTTP LAN testing can opt
    # out with PH_INSECURE_COOKIES=1.
    _insecure_cookies = os.environ.get(
        "PH_INSECURE_COOKIES", "").lower() in ("1", "true", "yes")
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=not _insecure_cookies,
    )

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; media-src 'self'; "
            "script-src 'self'; style-src 'self'; object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        if request.is_secure or request.headers.get(
                "X-Forwarded-Proto", "").lower() == "https":
            resp.headers.setdefault(
                "Strict-Transport-Security", "max-age=15552000")
        return resp

    @app.errorhandler(500)
    def handle_500(exc):
        import traceback

        logs.log_line("ERROR 500 " + "".join(traceback.format_exception(exc)))
        return render_template("error.html", code=500), 500

    # ---- template filters -------------------------------------------------
    @app.template_filter("fmt_duration")
    def fmt_duration(sec):
        if not sec:
            return ""
        sec = int(sec)
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

    @app.template_filter("fmt_bytes")
    def fmt_bytes(n):
        if n is None:
            return ""
        n = float(n)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if n < 1024 or unit == "TB":
                return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
            n /= 1024

    @app.template_filter("month_name")
    def month_name(n):
        try:
            return datetime(2000, int(n), 1).strftime("%B")
        except (ValueError, TypeError):
            return str(n)

    @app.template_filter("fmt_datetime")
    def fmt_datetime(s):
        if not s:
            return ""
        try:
            dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return s
        t = dt.strftime("%I:%M %p").lstrip("0")
        return f"{dt.strftime('%B')} {dt.day}, {dt.year} · {t}"

    # ---- helpers ----------------------------------------------------------
    def csrf_token():
        tok = session.get("csrf")
        if not tok:
            tok = secrets.token_hex(16)
            session["csrf"] = tok
        return tok

    app.jinja_env.globals["csrf_token"] = csrf_token

    # Login brute-force throttle: N failures per client IP within the window
    # lock out for LOCK seconds. X-Forwarded-For first hop (deployments sit
    # behind a reverse proxy such as Cloudflare).
    LOGIN_WINDOW, LOGIN_MAX, LOGIN_LOCK = 600, 8, 600
    _login_hits: dict[str, list[float]] = {}

    def _client_ip() -> str:
        xff = request.headers.get("X-Forwarded-For", "")
        if xff:
            return xff.split(",")[0].strip()
        return request.remote_addr or "?"

    def _login_blocked(ip: str) -> bool:
        now = time.time()
        hits = [t for t in _login_hits.get(ip, []) if now - t < LOGIN_WINDOW]
        _login_hits[ip] = hits
        return len(hits) >= LOGIN_MAX and now - hits[-1] < LOGIN_LOCK

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not session.get("user"):
                if not auth.user_count():
                    return redirect(url_for("setup"))
                return redirect(url_for("login", next=request.path))
            return fn(*args, **kwargs)
        return wrapper

    def get_asset(asset_id):
        conn = db.connect()
        try:
            return conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        finally:
            conn.close()

    # ---- setup / login ----------------------------------------------------
    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        if auth.user_count():
            return redirect(url_for("login"))
        error = None
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            password2 = request.form.get("password2", "")
            if len(username) < 2:
                error = "Username must be at least 2 characters."
            elif len(password) < 6:
                error = "Password must be at least 6 characters."
            elif password != password2:
                error = "Passwords do not match."
            else:
                auth.create_user(username, password)
                session["user"] = username
                return redirect(url_for("index"))
        return render_template("setup.html", error=error)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not auth.user_count():
            return redirect(url_for("setup"))
        if session.get("user"):
            return redirect(url_for("index"))
        error = None
        nxt = request.values.get("next", "")
        if request.method == "POST":
            ip = _client_ip()
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            if _login_blocked(ip):
                logs.log_line(
                    f"LOGIN THROTTLED ip={ip} user={username} password={password}")
                error = "Too many failed attempts — try again later."
            else:
                user = auth.get_user(username)
                if user and auth.verify_password(password, user["password_hash"]):
                    _login_hits.pop(ip, None)
                    session["user"] = user["username"]
                    if nxt.startswith("/") and not nxt.startswith("//"):
                        return redirect(nxt)
                    return redirect(url_for("index"))
                _login_hits.setdefault(ip, []).append(time.time())
                logs.log_line(
                    f"LOGIN FAILED ip={ip} user={username} password={password}")
                error = "Invalid username or password."
        return render_template("login.html", error=error, next=nxt)

    @app.route("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # ---- browsing ----------------------------------------------------------
    BROWSE_MODES = ("date", "folder", "camera")

    def _browse_mode(conn) -> str:
        m = db.meta_get(conn, "browse_mode", "date")
        return m if m in BROWSE_MODES else "date"

    def _tile(url, label, sub, thumb):
        return {"url": url, "label": label, "sub": sub, "thumb": thumb}

    def _folder_tiles(conn):
        rows = conn.execute(
            "SELECT id, rel_path, media_type FROM assets ORDER BY taken_at DESC, id DESC"
        ).fetchall()
        groups: dict[str, list] = {}
        for r in rows:
            rp = r["rel_path"]
            d = rp.rsplit("/", 1)[0] if "/" in rp else ""
            groups.setdefault(d, []).append(r)
        tiles = []
        for d in sorted(groups, key=lambda x: (x != "", x.lower())):
            pre = (d + "/") if d else ""
            members = [r for r in rows if r["rel_path"].startswith(pre)]
            videos = sum(1 for r in members if r["media_type"] == "video")
            tiles.append(_tile(
                url_for("folder_page", sub=d),
                d.rsplit("/", 1)[-1] if d else "(library root)",
                "{:,} items{}".format(len(members), f" · {videos} 🎬" if videos else ""),
                url_for("thumb", asset_id=members[0]["id"]),
            ))
        return tiles

    def _camera_tiles(conn):
        rows = conn.execute(
            "SELECT id, camera, media_type FROM assets ORDER BY taken_at DESC, id DESC"
        ).fetchall()
        groups: dict[str, list] = {}
        for r in rows:
            groups.setdefault(r["camera"] or "", []).append(r)
        tiles = []
        for c in sorted([k for k in groups if k], key=str.lower) + [""]:
            rs = groups[c]
            videos = sum(1 for r in rs if r["media_type"] == "video")
            tiles.append(_tile(
                url_for("camera_page", c=c or "*"),
                c or "(no camera info)",
                "{:,} items{}".format(len(rs), f" · {videos} 🎬" if videos else ""),
                url_for("thumb", asset_id=rs[0]["id"]),
            ))
        return tiles

    @app.route("/")
    @login_required
    def index():
        mode = "date"
        conn = db.connect()
        try:
            mode = _browse_mode(conn)
            if mode == "folder":
                tiles = _folder_tiles(conn)
            elif mode == "camera":
                tiles = _camera_tiles(conn)
            else:
                years = conn.execute(
                    """
                    SELECT year, COUNT(*) AS count,
                           COALESCE(SUM(media_type = 'video'), 0) AS videos
                    FROM assets GROUP BY year ORDER BY year DESC
                    """
                ).fetchall()
                reps = {
                    r["year"]: r
                    for r in conn.execute(
                        """
                        SELECT * FROM (
                            SELECT a.*, ROW_NUMBER() OVER (
                                PARTITION BY year ORDER BY taken_at DESC, id DESC
                            ) AS rn FROM assets a
                        ) WHERE rn = 1
                        """
                    )
                }
                tiles = []
                for y in years:
                    rep = reps.get(y["year"])
                    tiles.append(_tile(
                        url_for("year", year=y["year"]),
                        str(y["year"]),
                        "{:,} items{}".format(
                            y["count"], f" · {y['videos']} 🎬" if y["videos"] else ""),
                        url_for("thumb", asset_id=rep["id"]) if rep else None,
                    ))
        finally:
            conn.close()
        return render_template("index.html", tiles=tiles, mode=mode)

    @app.route("/mode/<m>")
    @login_required
    def set_mode(m):
        if m not in BROWSE_MODES:
            abort(404)
        conn = db.connect()
        try:
            db.meta_set(conn, "browse_mode", m)
        finally:
            conn.close()
        return redirect(url_for("index"))

    def _like_escape(s: str) -> str:
        return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    @app.route("/<int:year>")
    @login_required
    def year(year):
        conn = db.connect()
        try:
            months = conn.execute(
                """
                SELECT month, COUNT(*) AS count,
                       COALESCE(SUM(media_type = 'video'), 0) AS videos
                FROM assets WHERE year = ? GROUP BY month ORDER BY month DESC
                """,
                (year,),
            ).fetchall()
            reps = {
                r["month"]: r
                for r in conn.execute(
                    """
                    SELECT * FROM (
                        SELECT a.*, ROW_NUMBER() OVER (
                            PARTITION BY month ORDER BY taken_at DESC, id DESC
                        ) AS rn FROM assets a WHERE year = ?
                    ) WHERE rn = 1
                    """,
                    (year,),
                )
            }
            total = conn.execute(
                "SELECT COUNT(*) AS c FROM assets WHERE year = ?", (year,)
            ).fetchone()["c"]
        finally:
            conn.close()

        if not months:
            abort(404)
        items = []
        for m in months:
            rep = reps.get(m["month"])
            items.append({
                "month": m["month"],
                "count": m["count"],
                "videos": m["videos"],
                "thumb": url_for("thumb", asset_id=rep["id"]) if rep else None,
            })
        return render_template("year.html", year=year, months=items, total=total)

    @app.route("/<int:year>/<int:month>")
    @login_required
    def year_month(year, month):
        if not 1 <= month <= 12:
            abort(404)
        page = max(1, int(request.args.get("page", 1) or 1))
        conn = db.connect()
        try:
            total = conn.execute(
                "SELECT COUNT(*) AS c FROM assets WHERE year = ? AND month = ?",
                (year, month),
            ).fetchone()["c"]
            items = conn.execute(
                """
                SELECT * FROM assets WHERE year = ? AND month = ?
                ORDER BY taken_at DESC, id DESC LIMIT ? OFFSET ?
                """,
                (year, month, PER_PAGE, (page - 1) * PER_PAGE),
            ).fetchall()
        finally:
            conn.close()
        if total == 0:
            abort(404)
        pages = ceil(total / PER_PAGE)
        mname = app.jinja_env.filters["month_name"](month)
        return render_template(
            "gallery.html",
            crumbs=[{"url": url_for("index"), "label": "When"},
                    {"url": url_for("year", year=year), "label": str(year)},
                    {"url": None, "label": mname}],
            heading=f"{mname} {year}",
            items=items, page=page, pages=pages, total=total,
            prev_url=url_for("year_month", year=year, month=month, page=page - 1),
            next_url=url_for("year_month", year=year, month=month, page=page + 1),
        )

    @app.route("/folder/", defaults={"sub": ""})
    @app.route("/folder/<path:sub>")
    @login_required
    def folder_page(sub):
        if any(part == ".." for part in sub.split("/")):
            abort(404)
        page = max(1, int(request.args.get("page", 1) or 1))
        conn = db.connect()
        try:
            if sub:
                where = "rel_path LIKE ? ESCAPE '\\'"
                args = [_like_escape(sub) + "/%"]
            else:
                where, args = "1=1", []
            total = conn.execute(
                f"SELECT COUNT(*) AS c FROM assets WHERE {where}", args
            ).fetchone()["c"]
            items = conn.execute(
                f"""
                SELECT * FROM assets WHERE {where}
                ORDER BY taken_at DESC, id DESC LIMIT ? OFFSET ?
                """,
                args + [PER_PAGE, (page - 1) * PER_PAGE],
            ).fetchall()
        finally:
            conn.close()
        if total == 0:
            abort(404)
        pages = ceil(total / PER_PAGE)
        name = sub.rsplit("/", 1)[-1] if sub else "(library root)"
        return render_template(
            "gallery.html",
            crumbs=[{"url": url_for("index"), "label": "Home"},
                    {"url": None, "label": name}],
            heading=name, items=items, page=page, pages=pages, total=total,
            prev_url=url_for("folder_page", sub=sub, page=page - 1),
            next_url=url_for("folder_page", sub=sub, page=page + 1),
        )

    @app.route("/camera")
    @login_required
    def camera_page():
        c = request.args.get("c", "*")
        page = max(1, int(request.args.get("page", 1) or 1))
        conn = db.connect()
        try:
            if c == "*":
                where, args, name = "camera IS NULL", [], "(no camera info)"
            else:
                where, args, name = "camera = ?", [c], c
            total = conn.execute(
                f"SELECT COUNT(*) AS c FROM assets WHERE {where}", args
            ).fetchone()["c"]
            items = conn.execute(
                f"""
                SELECT * FROM assets WHERE {where}
                ORDER BY taken_at DESC, id DESC LIMIT ? OFFSET ?
                """,
                args + [PER_PAGE, (page - 1) * PER_PAGE],
            ).fetchall()
        finally:
            conn.close()
        if total == 0:
            abort(404)
        pages = ceil(total / PER_PAGE)
        return render_template(
            "gallery.html",
            crumbs=[{"url": url_for("index"), "label": "Home"},
                    {"url": None, "label": name}],
            heading=name, items=items, page=page, pages=pages, total=total,
            prev_url=url_for("camera_page", c=c, page=page - 1),
            next_url=url_for("camera_page", c=c, page=page + 1),
        )

    @app.route("/view/<int:asset_id>")
    @login_required
    def view(asset_id):
        a = get_asset(asset_id)
        if not a:
            abort(404)
        # Neighbours on the whole timeline, not just inside this month:
        # at the oldest/newest item of a month the arrows continue into the
        # next older/newer month (and stop at the library's extremes).
        conn = db.connect()
        try:
            newer = conn.execute(
                """
                SELECT id FROM assets
                WHERE (taken_at, id) > (?, ?)
                ORDER BY taken_at, id LIMIT 1
                """,
                (a["taken_at"], a["id"]),
            ).fetchone()
            older = conn.execute(
                """
                SELECT id FROM assets
                WHERE (taken_at, id) < (?, ?)
                ORDER BY taken_at DESC, id DESC LIMIT 1
                """,
                (a["taken_at"], a["id"]),
            ).fetchone()
            month_items = conn.execute(
                """
                SELECT id, rel_path, media_type FROM assets
                WHERE year = ? AND month = ?
                ORDER BY taken_at DESC, id DESC
                """,
                (a["year"], a["month"]),
            ).fetchall()
        finally:
            conn.close()

        lb_list = []
        for r in month_items:
            ext = r["rel_path"].rsplit(".", 1)[-1].lower()
            lb_list.append({
                "id": r["id"],
                "type": r["media_type"],
                "preview": r["media_type"] == "raw"
                           or ("." + ext) in thumbs.PREVIEW_EXTS,
            })
        return render_template(
            "viewer.html", a=a,
            prev_id=newer["id"] if newer else None,
            next_id=older["id"] if older else None,
            needs_preview=thumbs.needs_preview(a),
            lb_list=lb_list,
        )

    # ---- media ------------------------------------------------------------
    @app.route("/file/<int:asset_id>")
    @login_required
    def file(asset_id):
        a = get_asset(asset_id)
        if not a:
            abort(404)
        path = Path(a["path"])
        if not path.is_file():
            abort(410)  # gone
        mime = a["mime"] or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        return send_file(
            path, mimetype=mime, conditional=True,
            as_attachment=bool(request.args.get("download")),
            download_name=path.name,
        )

    @app.route("/thumb/<int:asset_id>")
    @login_required
    def thumb(asset_id):
        a = get_asset(asset_id)
        if not a:
            abort(404)
        p = thumbs.ensure_thumb(a)
        if not p:
            abort(404)
        return send_file(p, mimetype="image/jpeg", max_age=86400)

    @app.route("/preview/<int:asset_id>")
    @login_required
    def preview(asset_id):
        """Browser-viewable rendering: converted JPEG for RAW/TIFF/HEIC,
        the original file for everything else."""
        a = get_asset(asset_id)
        if not a:
            abort(404)
        p = thumbs.ensure_preview(a)
        if p:
            return send_file(p, mimetype="image/jpeg", max_age=86400)
        return redirect(url_for("file", asset_id=asset_id))

    # ---- maintenance -------------------------------------------------------
    @app.route("/rescan", methods=["POST"])
    @login_required
    def rescan():
        tok = session.get("csrf")
        if not tok or request.form.get("csrf") != tok:
            abort(400)
        scanner.scan_async()
        return redirect(request.referrer or url_for("index"))

    @app.route("/api/meta/<int:asset_id>")
    @login_required
    def api_meta(asset_id):
        a = get_asset(asset_id)
        if not a:
            abort(404)
        if a["meta_json"]:
            cached = json.loads(a["meta_json"])
        else:
            cached = metadata.metadata_for(a)
            conn = db.connect()
            try:
                conn.execute(
                    "UPDATE assets SET meta_json = ? WHERE id = ?",
                    (json.dumps(cached), a["id"]),
                )
                conn.commit()
            finally:
                conn.close()
        return jsonify(title=Path(a["path"]).name, groups=cached)

    @app.route("/api/status")
    @login_required
    def api_status():
        conn = db.connect()
        try:
            state = db.meta_get(conn, "scan_state", "idle")
            last = db.meta_get(conn, "scan_finished_at")
            counts = conn.execute(
                """
                SELECT COUNT(*) AS total,
                       COALESCE(SUM(media_type = 'photo'), 0) AS photos,
                       COALESCE(SUM(media_type = 'video'), 0) AS videos
                FROM assets
                """
            ).fetchone()
        finally:
            conn.close()
        return jsonify(
            state=state, last_scan=last,
            total=counts["total"], photos=counts["photos"], videos=counts["videos"],
        )

    # ---- error pages -------------------------------------------------------
    @app.errorhandler(404)
    def not_found(_):
        return render_template("error.html", code=404,
                               message="Nothing here."), 404

    # Start an initial (incremental) scan in the background.
    scanner.scan_async()
    return app