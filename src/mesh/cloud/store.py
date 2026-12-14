"""Persistent cloud accounts, relationships, and expiring bearer sessions."""

import hashlib
import secrets
import time

import sqlalchemy as sql
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy.exc import IntegrityError

metadata = sql.MetaData()
users = sql.Table(
    "users",
    metadata,
    sql.Column("name", sql.String(32), primary_key=True),
    sql.Column("password_hash", sql.Text, nullable=False),
    sql.Column("certificate", sql.Text, nullable=False),
)
renewals = sql.Table(
    "renewals",
    metadata,
    sql.Column("name", sql.String(32), sql.ForeignKey("users.name"), primary_key=True),
    sql.Column("certificate", sql.Text, nullable=False),
)
contacts = sql.Table(
    "contacts",
    metadata,
    sql.Column("first", sql.String(32), sql.ForeignKey("users.name"), primary_key=True),
    sql.Column(
        "second", sql.String(32), sql.ForeignKey("users.name"), primary_key=True
    ),
    sql.Column("requester", sql.String(32), nullable=False),
    sql.Column("accepted", sql.Boolean, nullable=False),
)
blocks = sql.Table(
    "blocks",
    metadata,
    sql.Column("owner", sql.String(32), sql.ForeignKey("users.name"), primary_key=True),
    sql.Column("peer", sql.String(32), sql.ForeignKey("users.name"), primary_key=True),
)
sessions = sql.Table(
    "sessions",
    metadata,
    sql.Column("digest", sql.String(64), primary_key=True),
    sql.Column("name", sql.String(32), sql.ForeignKey("users.name"), nullable=False),
    sql.Column("device", sql.String(16), nullable=False, server_default="unknown"),
    sql.Column("deadline", sql.BigInteger, nullable=False),
    sql.Column("expires", sql.Integer, nullable=False, index=True),
)
SESSION_SECONDS = 900
MAX_SESSION_SECONDS = 12 * 3600


class StoreError(Exception):
    """An account or relationship operation could not be completed."""


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def relationship(user: str, peer: str):
    first, second = sorted((user, peer))
    return (contacts.c.first == first) & (contacts.c.second == second)


class Store:
    def __init__(self, url: str) -> None:
        self.engine = sql.create_engine(url, hide_parameters=True)
        self.hasher = PasswordHasher()
        self.dummy_hash = self.hasher.hash(secrets.token_urlsafe())
        metadata.create_all(self.engine)
        if "device" not in {
            c["name"] for c in sql.inspect(self.engine).get_columns("sessions")
        }:
            with self.engine.begin() as db:
                db.execute(
                    sql.text(
                        "ALTER TABLE sessions ADD COLUMN device VARCHAR(16) NOT NULL DEFAULT 'unknown'"
                    )
                )
        # Pre-upgrade sessions have no absolute deadline. Expire them on migration.
        if "deadline" not in {
            c["name"] for c in sql.inspect(self.engine).get_columns("sessions")
        }:
            with self.engine.begin() as db:
                db.execute(
                    sql.text(
                        "ALTER TABLE sessions ADD COLUMN deadline BIGINT NOT NULL DEFAULT 0"
                    )
                )
                db.execute(sessions.delete().where(sessions.c.deadline == 0))

    def register(self, name: str, password: str, certificate: str) -> None:
        password_hash = self.hasher.hash(password)
        try:
            with self.engine.begin() as db:
                db.execute(
                    users.insert().values(
                        name=name, password_hash=password_hash, certificate=certificate
                    )
                )
        except IntegrityError as error:
            raise StoreError("Username unavailable") from error

    def login(self, name: str, password: str, device: str = "unknown") -> str:
        with self.engine.connect() as db:
            stored = db.scalar(
                sql.select(users.c.password_hash).where(users.c.name == name)
            )
        try:
            self.hasher.verify(stored or self.dummy_hash, password)
        except VerifyMismatchError as error:
            raise StoreError("Invalid credentials") from error
        if stored is None:
            raise StoreError("Invalid credentials")
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.engine.begin() as db:
            db.execute(sessions.delete().where(sessions.c.expires <= now))
            db.execute(
                sessions.insert().values(
                    digest=digest(token),
                    device=device,
                    name=name,
                    expires=now + SESSION_SECONDS,
                    deadline=now + MAX_SESSION_SECONDS,
                )
            )
        return token

    def authenticate(self, token: str, *, active: bool = True) -> str | None:
        now = int(time.time())
        valid = (
            sessions.c.digest == digest(token),
            sessions.c.expires > now,
            sessions.c.deadline > now,
        )
        with self.engine.begin() as db:
            if not active:
                return db.scalar(sql.select(sessions.c.name).where(*valid))
            return db.scalar(
                sessions.update()
                .where(*valid)
                .values(
                    expires=sql.case(
                        (
                            sessions.c.deadline < now + SESSION_SECONDS,
                            sessions.c.deadline,
                        ),
                        else_=now + SESSION_SECONDS,
                    )
                )
                .returning(sessions.c.name)
            )

    def renewal(self, name: str) -> str | None:
        with self.engine.connect() as db:
            return db.scalar(
                sql.select(renewals.c.certificate).where(renewals.c.name == name)
            )

    def save_renewal(self, name: str, pem: str) -> None:
        with self.engine.begin() as db:
            db.execute(renewals.delete().where(renewals.c.name == name))
            db.execute(renewals.insert().values(name=name, certificate=pem))

    def devices(self, name: str, current: str) -> list[dict]:
        now = int(time.time())
        with self.engine.connect() as db:
            rows = db.execute(
                sql.select(sessions).where(
                    sessions.c.name == name,
                    sessions.c.expires > now,
                    sessions.c.deadline > now,
                )
            )
            return [
                {
                    "id": digest(row.digest)[:20],
                    "device": row.device,
                    "current": row.digest == digest(current),
                    "login": row.deadline - MAX_SESSION_SECONDS,
                }
                for row in rows
            ]

    def revoke_device(self, name: str, current: str, identifier: str) -> bool:
        with self.engine.begin() as db:
            keys = db.scalars(
                sql.select(sessions.c.digest).where(
                    sessions.c.name == name, sessions.c.digest != digest(current)
                )
            )
            key = next((k for k in keys if digest(k)[:20] == identifier), None)
            if key is None:
                return False
            return (
                db.execute(
                    sessions.delete().where(
                        sessions.c.name == name, sessions.c.digest == key
                    )
                ).rowcount
                == 1
            )

    def revoke_others(self, name: str, current: str) -> None:
        with self.engine.begin() as db:
            db.execute(
                sessions.delete().where(
                    sessions.c.name == name, sessions.c.digest != digest(current)
                )
            )

    def logout(self, token: str) -> None:
        with self.engine.begin() as db:
            db.execute(sessions.delete().where(sessions.c.digest == digest(token)))

    def allowed(self, user: str, peer: str) -> bool:
        with self.engine.connect() as db:
            blocked = db.scalar(
                sql.select(blocks.c.owner)
                .where(
                    ((blocks.c.owner == user) & (blocks.c.peer == peer))
                    | ((blocks.c.owner == peer) & (blocks.c.peer == user))
                )
                .limit(1)
            )
            return blocked is None and bool(
                db.scalar(
                    sql.select(contacts.c.accepted).where(relationship(user, peer))
                )
            )

    def change_contact(self, user: str, peer: str, action: str) -> None:
        condition = relationship(user, peer)
        first, second = sorted((user, peer))
        try:
            with self.engine.begin() as db:
                if (
                    user == peer
                    or db.scalar(sql.select(users.c.name).where(users.c.name == peer))
                    is None
                ):
                    raise StoreError("Contact unavailable")
                if action == "request":
                    blocked = db.scalar(
                        sql.select(blocks.c.owner)
                        .where(
                            ((blocks.c.owner == user) & (blocks.c.peer == peer))
                            | ((blocks.c.owner == peer) & (blocks.c.peer == user))
                        )
                        .limit(1)
                    )
                    if blocked:
                        raise StoreError("Contact unavailable")
                    db.execute(
                        contacts.insert().values(
                            first=first, second=second, requester=user, accepted=False
                        )
                    )
                elif action == "accept":
                    result = db.execute(
                        contacts.update()
                        .where(
                            condition,
                            contacts.c.requester == peer,
                            contacts.c.accepted.is_(False),
                        )
                        .values(accepted=True)
                    )
                    if not result.rowcount:
                        raise StoreError("No incoming request")
                elif action in {"remove", "block"}:
                    db.execute(contacts.delete().where(condition))
                    if action == "block":
                        db.execute(blocks.insert().values(owner=user, peer=peer))
                elif action == "unblock":
                    db.execute(
                        blocks.delete().where(
                            blocks.c.owner == user, blocks.c.peer == peer
                        )
                    )
        except IntegrityError as error:
            raise StoreError("Contact action unavailable") from error

    def list_contacts(self, user: str) -> list[dict[str, str]]:
        with self.engine.connect() as db:
            rows = db.execute(
                sql.select(contacts).where(
                    (contacts.c.first == user) | (contacts.c.second == user)
                )
            )
            return [
                {
                    "name": row.second if row.first == user else row.first,
                    "status": "accepted"
                    if row.accepted
                    else "outgoing"
                    if row.requester == user
                    else "incoming",
                }
                for row in rows
            ]

    def certificate(self, user: str) -> str:
        with self.engine.connect() as db:
            certificate = db.scalar(
                sql.select(users.c.certificate).where(users.c.name == user)
            )
        if certificate is None:
            raise StoreError("Contact unavailable")
        return certificate
