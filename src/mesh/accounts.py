"""Local accounts and loopback session presence."""

import hmac
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from hashlib import scrypt
from pathlib import Path


class AccountError(Exception):
    """A local account request failed."""


class Accounts:
    def __init__(self, directory: Path) -> None:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "accounts.sqlite3"
        with self.database() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS accounts "
                "(username TEXT PRIMARY KEY, salt BLOB NOT NULL, digest BLOB NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS sessions "
                "(id TEXT PRIMARY KEY, device TEXT, username TEXT, port INTEGER, "
                "fingerprint TEXT, expires REAL)"
            )

    @contextmanager
    def database(self):
        connection = sqlite3.connect(self.path)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def register(self, username: str, password: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", username):
            raise AccountError(
                "Use 1–32 letters, numbers, underscores, or hyphens for the username."
            )
        if not 8 <= len(password) <= 128:
            raise AccountError("Use a password between 8 and 128 characters.")
        salt = secrets.token_bytes(16)
        try:
            with self.database() as db:
                db.execute(
                    "INSERT INTO accounts VALUES (?, ?, ?)",
                    (username.lower(), salt, password_digest(password, salt)),
                )
        except sqlite3.IntegrityError as error:
            raise AccountError(
                "That username already exists on this computer."
            ) from error

    def authenticate(self, username: str, password: str) -> str:
        username = username.lower()
        with self.database() as db:
            record = db.execute(
                "SELECT salt, digest FROM accounts WHERE username = ?", (username,)
            ).fetchone()
        if (
            record is None
            or len(password) > 128
            or not hmac.compare_digest(password_digest(password, record[0]), record[1])
        ):
            raise AccountError("Incorrect username or password.")
        return username

    def advertise(
        self, session: str, device: str, username: str, port: int, pin: str
    ) -> None:
        with self.database() as db:
            db.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET expires = excluded.expires",
                (session, device, username, port, pin, time.time() + 15),
            )
            db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))

    def peers(self, session: str) -> list[tuple[str, str, int, str]]:
        with self.database() as db:
            return db.execute(
                "SELECT device, username, port, fingerprint FROM sessions "
                "WHERE id != ? AND expires >= ? ORDER BY device, username, id",
                (session, time.time()),
            ).fetchall()

    def active_user(self, session: str) -> str | None:
        with self.database() as db:
            row = db.execute(
                "SELECT username FROM sessions WHERE id = ? AND expires >= ?",
                (session, time.time()),
            ).fetchone()
        return row[0] if row else None

    def remove(self, session: str) -> None:
        with self.database() as db:
            db.execute("DELETE FROM sessions WHERE id = ?", (session,))


def password_digest(password: str, salt: bytes) -> bytes:
    return scrypt(
        password.encode("utf-8"), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2
    )
