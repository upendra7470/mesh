"""Encrypted, device-local outbox for verified conversations."""

import asyncio
import os
import re
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from mesh.chat import ChatError
from mesh.cloud.conversation import Conversation, visible
from mesh.cloud.transport import MAX_TEXT, EncryptedStream, escape_text


class Outbox:
    def __init__(self, directory: Path, peer: str, pin: str):
        self.path = directory / "delivery.sqlite3"
        self.contact = f"{peer}:{pin}"
        key = HKDF(
            algorithm=hashes.SHA256(), length=32, salt=None, info=b"mesh-delivery-v1"
        ).derive((directory / "key.pem").read_bytes())
        self.cipher = AESGCM(key)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS pending(
                    contact TEXT, id TEXT, payload BLOB, PRIMARY KEY(contact,id));
                CREATE TABLE IF NOT EXISTS receipts(
                    contact TEXT, id TEXT, PRIMARY KEY(contact,id));
            """)

    def enqueue(self, text: str) -> str:
        if not 0 < len(text.encode()) <= MAX_TEXT:
            raise ChatError("Messages must contain 1–4,096 UTF-8 bytes.")
        mid = secrets.token_hex(16)
        nonce = os.urandom(12)
        data = self.cipher.encrypt(nonce, text.encode(), (self.contact + mid).encode())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if (
                db.execute(
                    "SELECT count(*) FROM pending WHERE contact=?", (self.contact,)
                ).fetchone()[0]
                >= 100
            ):
                raise ChatError("Outbox full. Deliver pending messages first.")
            db.execute(
                "INSERT INTO pending VALUES(?,?,?)", (self.contact, mid, nonce + data)
            )
        return mid

    def pending(self) -> list[tuple[str, str]]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT id,payload FROM pending WHERE contact=? ORDER BY rowid",
                (self.contact,),
            ).fetchall()
        return [
            (
                mid,
                self.cipher.decrypt(
                    data[:12], data[12:], (self.contact + mid).encode()
                ).decode(),
            )
            for mid, data in rows
        ]

    def acknowledge(self, mid: str) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            return (
                db.execute(
                    "DELETE FROM pending WHERE contact=? AND id=?", (self.contact, mid)
                ).rowcount
                == 1
            )

    def received(self, mid: str) -> bool:
        with closing(sqlite3.connect(self.path)) as db:
            return (
                db.execute(
                    "SELECT 1 FROM receipts WHERE contact=? AND id=?",
                    (self.contact, mid),
                ).fetchone()
                is not None
            )

    def remember(self, mid: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO receipts VALUES(?,?)", (self.contact, mid)
            )
            db.execute(
                """DELETE FROM receipts WHERE contact=? AND rowid <=
                       (SELECT rowid FROM receipts WHERE contact=? ORDER BY rowid DESC LIMIT 1 OFFSET 4096)""",
                (self.contact, self.contact),
            )


class Delivery:
    """Keep receipts out of the UI and out of sequential file downloads."""

    def __init__(self, stream: EncryptedStream, outbox: Outbox):
        self.conversation = Conversation()
        self.stream = stream
        self.outbox = outbox
        self.offset: asyncio.Future[int] | None = None
        self.last = ""
        self.notify = lambda message: print(visible(message), flush=True)

    async def retry(self) -> None:
        for mid, text in self.outbox.pending():
            self.conversation.add(mid, text, mine=True)
            await self.stream.send("M" + mid + text)

    async def send_text(self, text: str) -> None:
        mid = self.outbox.enqueue(text)
        self.conversation.add(mid, text, mine=True)
        await self.stream.send("M" + mid + text)

    async def command(self, line: str) -> bool:
        cmd, _, args = line.partition(" ")
        if cmd == "/search":
            for result in self.conversation.search(args) or ["No matches."]:
                self.notify(result)
            return True
        if cmd not in ("/reply", "/react", "/delete", "/edit"):
            return False
        prefix, _, text = args.partition(" ")
        try:
            mid = self.conversation.match(prefix)
            if cmd == "/reply":
                reply = f"↪ {mid[:8]} · {text}"
                if not text or len(reply.encode()) > MAX_TEXT:
                    raise ValueError(
                        "Choose a nonempty reply within the message limit."
                    )
                await self.send_text(reply)
                self.notify(reply)
            elif self.stream.actions:
                code = {"/react": "R", "/edit": "E", "/delete": "D"}[cmd]
                result = self.conversation.apply(code, mid, text, mine=True)
                await self.stream.send(code + mid + text)
                self.notify(result)
            else:
                self.notify("Both clients need support for message changes.")
        except ValueError as error:
            self.notify(str(error))
        return True

    async def send(self, text: str) -> None:
        await self.stream.send("F" + text)

    async def receive(self) -> str:
        # The previous message reached the UI before it requested the next one.
        if self.last:
            self.outbox.remember(self.last)
            await self.stream.send("A" + self.last)
            self.last = ""
        while True:
            frame = await self.stream.receive()
            if (
                frame.startswith("R")
                and self.offset
                and not self.offset.done()
                and len(frame) <= 9
                and frame[1:].isdecimal()
            ):
                self.offset.set_result(int(frame[1:]))
                continue
            if frame.startswith(
                ("Fmesh-transfer-v2:", "Fmesh-transfer-v1:", "Fmesh-attachment-v1:")
            ):
                return frame[1:]
            kind, mid, text = frame[:1], frame[1:33], frame[33:]
            if not re.fullmatch("[0-9a-f]{32}", mid):
                raise ChatError("Invalid delivery identifier.")
            if kind in ("D", "E", "R") and self.stream.actions:
                try:
                    notice = self.conversation.apply(kind, mid, text, mine=False)
                    self.notify("Contact · " + notice)
                except ValueError:
                    self.notify("Ignored an invalid message change.")
            elif kind == "A" and not text:
                if self.outbox.acknowledge(mid):
                    self.notify("Delivered · " + mid[:8])
            elif kind == "M" and text:
                if self.outbox.received(mid):
                    await self.stream.send("A" + mid)
                    continue
                self.conversation.add(mid, text, mine=False)
                self.last = mid
                return escape_text(text)
            else:
                raise ChatError("Invalid delivery frame.")
