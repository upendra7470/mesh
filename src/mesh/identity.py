"""Persist a local identity independently of its display name."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4


class ProfileError(Exception):
    """The local profile could not be read or written."""


@dataclass(frozen=True, slots=True)
class PeerIdentity:
    """The UUID and display name printed by the profile command."""

    id: UUID
    name: str


def save_identity(directory: Path, name: str) -> PeerIdentity:
    name = name.strip()
    if not 1 <= len(name) <= 64 or not name.isprintable():
        raise ProfileError("Use a printable name between 1 and 64 characters.")

    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (
            closing(sqlite3.connect(directory / "profile.sqlite3")) as database,
            database,
        ):
            database.execute(
                "CREATE TABLE IF NOT EXISTS profile "
                "(singleton INTEGER PRIMARY KEY CHECK (singleton = 1), id TEXT NOT NULL, name TEXT NOT NULL)"
            )
            # Reserve the write transaction before reading. Concurrent first runs
            # then agree on the same UUID instead of generating two different ones.
            database.execute("BEGIN IMMEDIATE")
            row = database.execute(
                "SELECT id FROM profile WHERE singleton = 1"
            ).fetchone()
            peer_id = uuid4() if row is None else UUID(row[0])
            database.execute(
                "INSERT INTO profile VALUES (1, ?, ?) "
                "ON CONFLICT(singleton) DO UPDATE SET name = excluded.name",
                (str(peer_id), name),
            )
    except (OSError, sqlite3.Error, ValueError) as error:
        raise ProfileError(
            f"Could not save the Mesh profile in {directory}: {error}"
        ) from error

    return PeerIdentity(peer_id, name)
