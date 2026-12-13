"""Local accounts and loopback session presence."""

import hmac
import re
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from hashlib import scrypt
from pathlib import Path

SESSION_LIFETIME_SECONDS = 15


class AccountError(Exception):
    """A local account request failed."""


class Accounts:
    """Store local login records and a directory of short-lived sessions."""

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
    def database(self) -> Iterator[sqlite3.Connection]:
        """Commit on success, roll back on errors, then close the connection."""
        with closing(sqlite3.connect(self.path)) as connection, connection:
            yield connection

    def register(self, username: str, password: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", username):
            raise AccountError(
                "Use 1–32 letters, numbers, underscores, or hyphens for the username."
            )
        if not password.strip() or len(password) > 128:
            raise AccountError("Use a nonblank password between 1 and 128 characters.")
        # A separate random salt gives identical passwords different stored digests.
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

    def change_password(self, username: str, current: str, new: str) -> None:
        """Only replace the local password after the relay accepted the change."""
        if not new.strip() or len(new) > 128:
            raise AccountError("Use a nonblank password between 1 and 128 characters.")
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            self.authenticate(username, current)
            salt = secrets.token_bytes(16)
            db.execute(
                "UPDATE accounts SET salt=?, digest=? WHERE username=?",
                (salt, password_digest(new, salt), username.lower()),
            )

    def exists(self, username: str) -> bool:
        with self.database() as db:
            return (
                db.execute(
                    "SELECT 1 FROM accounts WHERE username = ?", (username.lower(),)
                ).fetchone()
                is not None
            )

    def authenticate(self, username: str, password: str) -> str:
        username = username.lower()
        with self.database() as db:
            record = db.execute(
                "SELECT salt, digest FROM accounts WHERE username = ?", (username,)
            ).fetchone()
        if record is None or len(password) > 128:
            raise AccountError("Incorrect username or password.")
        salt, saved_digest = record
        entered_digest = password_digest(password, salt)
        if not hmac.compare_digest(entered_digest, saved_digest):
            raise AccountError("Incorrect username or password.")
        return username

    def advertise(self, session: str, username: str, port: int, pin: str) -> None:
        # A session expires if its process crashes and stops refreshing it.
        now = time.time()
        expires = now + SESSION_LIFETIME_SECONDS
        with self.database() as db:
            # Populate the old device column so earlier local databases still work.
            db.execute(
                "INSERT INTO sessions (id, device, username, port, fingerprint, expires) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET expires = excluded.expires",
                (session, username, username, port, pin, expires),
            )
            db.execute("DELETE FROM sessions WHERE expires < ?", (now,))

    def peers(self, session: str) -> list[tuple[str, int, str]]:
        with self.database() as db:
            return db.execute(
                "SELECT username, port, fingerprint FROM sessions "
                "WHERE id != ? AND expires >= ? ORDER BY username, id",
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
    """Derive a digest for storage and later password checks."""
    return scrypt(
        password.encode("utf-8"), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2
    )
