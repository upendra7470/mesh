"""Optional encrypted transcript stored alongside the local account identity."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class History:
    def __init__(self, directory: Path, peer: str) -> None:
        self.path = directory / "history.sqlite3"
        self.peer = peer
        key = HKDF(
            algorithm=hashes.SHA256(), length=32, salt=None, info=b"mesh-history-v1"
        ).derive((directory / "key.pem").read_bytes())
        self.cipher = AESGCM(key)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS messages(peer TEXT, data BLOB)")

    def append(self, sender: str, message: str) -> None:
        nonce = os.urandom(12)
        data = self.cipher.encrypt(
            nonce, f"{sender}: {message}".encode(), self.peer.encode()
        )
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO messages VALUES (?, ?)", (self.peer, nonce + data))

    def recent(self) -> list[str]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT data FROM messages WHERE peer=? ORDER BY rowid DESC LIMIT 30",
                (self.peer,),
            ).fetchall()
        return [
            self.cipher.decrypt(data[:12], data[12:], self.peer.encode()).decode()
            for (data,) in reversed(rows)
        ]
