"""Store opaque envelopes only for mutually accepted contacts."""

import time

import sqlalchemy as sql
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from mesh.chat import ChatError
from mesh.cloud.store import Store, metadata
from mesh.security.mail import verify

keys = sql.Table(
    "mail_keys",
    metadata,
    sql.Column("name", sql.String(32), primary_key=True),
    sql.Column("public", sql.String(64)),
    sql.Column("signature", sql.String(256)),
)
mail = sql.Table(
    "mail",
    metadata,
    sql.Column("seq", sql.Integer, primary_key=True),
    sql.Column("sender", sql.String(32), index=True),
    sql.Column("recipient", sql.String(32), index=True),
    sql.Column("mid", sql.String(32)),
    sql.Column("body", sql.Text),
    sql.Column("created", sql.BigInteger, index=True),
    sql.UniqueConstraint("sender", "recipient", "mid"),
    sqlite_autoincrement=True,
)


class Bundle(BaseModel):
    public: str = Field(pattern="^[a-f0-9]{64}$")
    signature: str = Field(max_length=256)


class Envelope(BaseModel):
    mid: str = Field(pattern="^[a-f0-9]{32}$")
    body: str = Field(pattern="^[a-zA-Z0-9+/=]+$", min_length=56, max_length=7900)


def register(store: Store, name, data: Bundle):
    try:
        verify(name, store.certificate(name), data.model_dump())
    except ChatError as exc:
        raise HTTPException(422, "Invalid inbox key") from exc
    with store.engine.begin() as db:
        current = db.scalar(sql.select(keys.c.public).where(keys.c.name == name))
        if current and current != data.public:
            raise HTTPException(409, "Identity mismatch")
        if not current:
            db.execute(keys.insert().values(name=name, **data.model_dump()))
    return {"status": "ready"}


def exchange(store: Store, name, peer, after=0, data: Envelope | None = None):
    if not store.allowed(name, peer):
        raise HTTPException(403, "Unavailable contact")
    now = int(time.time())
    cutoff = now - 30 * 86400
    outgoing = (mail.c.sender == name) & (mail.c.recipient == peer)
    incoming = (mail.c.sender == peer) & (mail.c.recipient == name)
    with store.engine.begin() as db:
        if data:
            db.execute(mail.delete().where(mail.c.created < cutoff))
            old = db.scalar(
                sql.select(mail.c.body).where(outgoing, mail.c.mid == data.mid)
            )
            if old and old != data.body:
                raise HTTPException(409, "Conflicting message")
            if not old:
                count = db.scalar(
                    sql.select(sql.func.count())
                    .select_from(mail)
                    .where(mail.c.sender == name)
                )
                if (count or 0) >= 20000:
                    raise HTTPException(429, "Mailbox quota reached")
                db.execute(
                    mail.insert().values(
                        sender=name, recipient=peer, created=now, **data.model_dump()
                    )
                )
            return {"status": "stored"}
        key = db.execute(sql.select(keys).where(keys.c.name == peer)).mappings().first()
        items = db.execute(
            sql.select(mail)
            .where(outgoing | incoming, mail.c.seq > after, mail.c.created >= cutoff)
            .order_by(mail.c.seq)
            .limit(12)
        ).mappings()
        return {
            "key": dict(key) if key else None,
            "items": [dict(row) for row in items],
        }


def install(app: FastAPI, authenticate, name_of):
    @app.get("/v1/session")
    async def session(authorization: str | None = Header(default=None)):
        name, _ = await authenticate(authorization, active=False)
        store = app.state.store
        cert = await run_in_threadpool(store.certificate, name)
        return {
            "name": name,
            "certificate": cert,
            "renewed": await run_in_threadpool(store.renewal, name) or cert,
        }

    @app.post("/v1/session/activity")
    async def activity(authorization: str | None = Header(default=None)):
        await authenticate(authorization)
        return {"status": "ok"}

    @app.post("/v1/mail")
    async def enroll(data: Bundle, authorization: str | None = Header(default=None)):
        name, _ = await authenticate(authorization)
        return await run_in_threadpool(register, app.state.store, name, data)

    @app.get("/v1/mail/{peer}")
    async def read(
        peer: str, after: int = 0, authorization: str | None = Header(default=None)
    ):
        name, _ = await authenticate(authorization, active=False)
        return await run_in_threadpool(
            exchange, app.state.store, name, name_of(peer), after
        )

    @app.post("/v1/mail/{peer}")
    async def write(
        peer: str, data: Envelope, authorization: str | None = Header(default=None)
    ):
        name, _ = await authenticate(authorization, active=False)
        return await run_in_threadpool(
            exchange, app.state.store, name, name_of(peer), 0, data
        )
