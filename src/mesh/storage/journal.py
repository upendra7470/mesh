"""The journal persists ciphertext, retry state and per-contact cursors."""

import sqlite3
from contextlib import closing, contextmanager


class Journal:
    def __init__(self, home):
        self.path = home / "inbox.sqlite3"
        with self.open() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS entries(peer TEXT,sender TEXT,recipient TEXT,mid TEXT,body TEXT,state TEXT,unread INTEGER,PRIMARY KEY(sender,recipient,mid));
            CREATE TABLE IF NOT EXISTS cursors(peer TEXT PRIMARY KEY,seq INTEGER);
            """)

    @contextmanager
    def open(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def cursor(self, peer):
        with self.open() as db:
            row = db.execute("SELECT seq FROM cursors WHERE peer=?", (peer,)).fetchone()
            return row[0] if row else 0

    def advance(self, peer, seq):
        with self.open() as db:
            db.execute(
                "INSERT INTO cursors VALUES(?,?) ON CONFLICT(peer) DO UPDATE SET seq=max(seq,excluded.seq)",
                (peer, seq),
            )

    def append(self, peer, item, state, unread=False, receipt=""):
        with self.open() as db:
            added = db.execute(
                "INSERT OR IGNORE INTO entries VALUES(?,?,?,?,?,?,?)",
                (
                    peer,
                    item["sender"],
                    item["recipient"],
                    item["mid"],
                    item["body"],
                    state,
                    unread,
                ),
            ).rowcount
            if receipt:
                db.execute(
                    "UPDATE entries SET state='delivered' WHERE recipient=? AND mid=?",
                    (peer, receipt),
                )
            return bool(added)

    def stored(self, item):
        with self.open() as db:
            db.execute(
                "UPDATE entries SET state='stored' WHERE recipient=? AND mid=? AND state='pending'",
                (item["recipient"], item["mid"]),
            )

    def rows(self, peer, pending=False):
        with self.open() as db:
            where = " AND state='pending'" if pending else ""
            return [
                dict(row)
                for row in db.execute(
                    "SELECT rowid AS position,* FROM entries WHERE peer=?"
                    + where
                    + " ORDER BY rowid",
                    (peer,),
                )
            ]

    def unread(self, peer, clear=False):
        with self.open() as db:
            if clear:
                db.execute(
                    "UPDATE entries SET unread=0 WHERE peer=? AND unread=1", (peer,)
                )
            return db.execute(
                "SELECT count(*) FROM entries WHERE peer=? AND unread=1", (peer,)
            ).fetchone()[0]
