"""User accounts: PBKDF2-SHA256 password hashing, stored in SQLite."""

import hashlib
import hmac
import secrets

from . import db

ITERATIONS = 200_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _algo, iters, salt_hex, hash_hex = stored.split("$")
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters)
        )
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (ValueError, AttributeError):
        return False


def user_count() -> int:
    conn = db.connect()
    try:
        return conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    finally:
        conn.close()


def get_user(username: str):
    conn = db.connect()
    try:
        return conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
    finally:
        conn.close()


def create_user(username: str, password: str) -> int:
    conn = db.connect()
    try:
        cur = conn.execute(
            "INSERT INTO users(username, password_hash) VALUES(?, ?)",
            (username, hash_password(password)),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()