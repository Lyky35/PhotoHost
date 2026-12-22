"""Flask app: auth, date-based browsing (year -> month), media serving."""

import json
import mimetypes
from datetime import datetime
from functools import wraps
from math import ceil
from pathlib import Path

from flask import (Flask, abort, jsonify, redirect, render_template,
                   request, session, url_for, send_file)

from . import auth, db, metadata, scanner, thumbs
from .config import PER_PAGE


def create_app() -> Flask:
    app = Flask(__name__)
    app.secret_key = db.get_secret_key()
    db.init_db()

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
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            user = auth.get_user(username)
            if user and auth.verify_password(password, user["password_hash"]):
                session["user"] = user["username"]
                if nxt.startswith("/") and not nxt.startswith("//"):
                    return redirect(nxt)
                return redirect(url_for("index"))
            error = "Invalid username or password."
        return render_template("login.html", error=error, next=nxt)

    @app.route("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # ---- browsing ----------------------------------------------------------
    @app.route("/")
    @login_required
    def index():
        conn = db.connect()
        try:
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
        finally:
            conn.close()

        items = []
        for y in years:
            rep = reps.get(y["year"])
            items.append({
                "year": y["year"],
                "count": y["count"],
                "videos": y["videos"],
                "thumb": url_for("thumb", asset_id=rep["id"]) if rep else None,
            })
        return render_template("index.html", years=items)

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
        sort = request.args.get("sort", "date")
        if sort not in ("date", "folder", "camera"):
            sort = "date"
        order = {
            "date": "taken_at DESC, id DESC",
            "folder": "rel_path ASC, id ASC",
            # cameras first (A-Z), then date; videos (no camera) sort last
            "camera": ("CASE WHEN camera IS NULL THEN 1 ELSE 0 END, "
                       "camera ASC, taken_at DESC, id DESC"),
        }[sort]
        conn = db.connect()
        try:
            total = conn.execute(
                "SELECT COUNT(*) AS c FROM assets WHERE year = ? AND month = ?",
                (year, month),
            ).fetchone()["c"]
            items = conn.execute(
                f"""
                SELECT * FROM assets WHERE year = ? AND month = ?
                ORDER BY {order} LIMIT ? OFFSET ?
                """,
                (year, month, PER_PAGE, (page - 1) * PER_PAGE),
            ).fetchall()
        finally:
            conn.close()
        if total == 0:
            abort(404)
        pages = ceil(total / PER_PAGE)
        return render_template(
            "gallery.html", year=year, month=month, items=items,
            page=page, pages=pages, total=total, sort=sort,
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
        finally:
            conn.close()

        ext = Path(a["path"]).suffix.lower().lstrip(".")
        return render_template(
            "viewer.html", a=a,
            prev_id=newer["id"] if newer else None,
            next_id=older["id"] if older else None,
            is_heic=ext in ("heic", "heif"),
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

    # ---- maintenance -------------------------------------------------------
    @app.route("/rescan", methods=["POST"])
    @login_required
    def rescan():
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