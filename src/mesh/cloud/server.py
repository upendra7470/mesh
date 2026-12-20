"""Single-worker Mesh Cloud API and bounded, ciphertext-only WebSocket relay."""

import asyncio
import os
import re
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Literal

import uvicorn
from cryptography import x509
from fastapi import (
    FastAPI,
    Header,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from mesh.chat import ChatError
from mesh.cloud.renewal import validate_renewal
from mesh.cloud.store import SESSION_SECONDS, Store, StoreError

LIMIT = 16_384
MAX_CONNECTIONS = 128
USERNAME = re.compile(r"[a-z0-9_-]{1,32}", re.ASCII)
BEARER = re.compile(r"Bearer ([A-Za-z0-9_-]{43})", re.ASCII)


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(max_length=32)
    password: str = Field(min_length=1, max_length=128)


class Registration(Login):
    certificate: str = Field(max_length=4096)


class Renewal(BaseModel):
    certificate: str = Field(max_length=4096)


class ContactAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["request", "accept", "remove", "block", "unblock"]


@dataclass
class Link:
    interrupted: bool = False
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    queue: asyncio.Queue[bytes | None] = field(default_factory=lambda: asyncio.Queue(8))


def name_of(raw: str) -> str:
    name = raw.lower()
    if not USERNAME.fullmatch(name):
        raise HTTPException(422, "Invalid username")
    return name


def token_of(header: str | None) -> str:
    match = BEARER.fullmatch(header or "")
    if not match:
        raise HTTPException(401, "Authentication required")
    return match[1]


def create_app(database_url: str | None = None) -> FastAPI:
    setting = "MESH_CLOUD_MIN_PASSWORD_LENGTH"
    error_message = f"{setting} must be an integer between 1 and 128."
    try:
        minimum_password_length = int(os.getenv(setting, "12"))
    except ValueError as error:
        raise ValueError(error_message) from error
    if not 1 <= minimum_password_length <= 128:
        raise ValueError(error_message)

    permission_version = 0
    links: dict[tuple[str, str, str], Link] = {}
    attempts: dict[str, int] = {}
    presence: dict[str, tuple[str, float]] = {}
    window = -1
    hashing = asyncio.Semaphore(4)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        url = database_url or os.getenv(
            "MESH_CLOUD_DATABASE", "sqlite:///mesh-cloud.sqlite3"
        )
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url.removeprefix("postgres://")
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url.removeprefix("postgresql://")
        app.state.store = await run_in_threadpool(Store, url)
        try:
            yield
        finally:
            await run_in_threadpool(app.state.store.engine.dispose)

    app = FastAPI(lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(
        _request: Request, _error: RequestValidationError
    ) -> JSONResponse:
        # Pydantic's default error response can include the original credential input.
        return JSONResponse({"detail": "Invalid request fields"}, status_code=422)

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        if request.method == "POST":
            length = request.headers.get("content-length", "")
            if not re.fullmatch(r"[0-9]{1,5}", length) or int(length) > 8192:
                return JSONResponse(
                    {"detail": "A bounded request body is required"}, status_code=413
                )
        return await call_next(request)

    def throttle(request: Request) -> None:
        nonlocal window
        minute = int(time.monotonic() // 60)
        if window != minute:
            window = minute
            attempts.clear()
        ip = request.client.host if request.client else "unknown"
        if (len(attempts) >= 1024 and ip not in attempts) or attempts.get(ip, 0) >= 24:
            raise HTTPException(429, "Try again in a minute")
        attempts[ip] = attempts.get(ip, 0) + 1

    async def authenticate(
        header: str | None, *, active: bool = True
    ) -> tuple[str, str]:
        token = token_of(header)
        user = await run_in_threadpool(
            app.state.store.authenticate, token, active=active
        )
        if user is None:
            raise HTTPException(401, "Session expired or revoked")
        return user, token

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    async def readiness() -> dict[str, str]:
        from sqlalchemy import text

        def check() -> None:
            with app.state.store.engine.connect() as db:
                db.execute(text("SELECT 1"))

        await run_in_threadpool(check)
        return {"status": "ready"}

    @app.post("/v1/register", status_code=201)
    async def register(data: Registration, request: Request) -> dict[str, str]:
        throttle(request)
        if len(data.password) < minimum_password_length or not data.password.strip():
            raise HTTPException(
                422,
                f"Use a nonblank cloud password between {minimum_password_length} "
                "and 128 characters.",
            )
        user = name_of(data.username)
        try:
            x509.load_pem_x509_certificate(data.certificate.encode())
        except ValueError as error:
            raise HTTPException(422, "Invalid certificate") from error
        try:
            async with hashing:
                await run_in_threadpool(
                    app.state.store.register, user, data.password, data.certificate
                )
        except StoreError as error:
            raise HTTPException(409, str(error)) from error
        return {"username": user}

    @app.post("/v1/login")
    async def login(data: Login, request: Request) -> dict[str, str | int]:
        throttle(request)
        user = name_of(data.username)
        try:
            async with hashing:
                device = request.headers.get("x-mesh-platform", "unknown")
                if device not in ("Windows", "Darwin", "Linux"):
                    device = "unknown"
                token = await run_in_threadpool(
                    app.state.store.login, user, data.password, device
                )
        except StoreError as error:
            raise HTTPException(401, str(error)) from error
        mark_online(user, token)
        certificate = await run_in_threadpool(app.state.store.certificate, user)
        return {
            "token": token,
            "expires_in": SESSION_SECONDS,
            "certificate": certificate,
            "renewed": await run_in_threadpool(app.state.store.renewal, user)
            or certificate,
        }

    @app.post("/v1/renew")
    async def renew(
        data: Renewal, authorization: str | None = Header(default=None)
    ) -> dict[str, str]:
        user, _ = await authenticate(authorization)
        original = await run_in_threadpool(app.state.store.certificate, user)
        try:
            validate_renewal(original, data.certificate)
        except (ChatError, ValueError) as error:
            raise HTTPException(422, "Invalid certificate renewal") from error
        await run_in_threadpool(app.state.store.save_renewal, user, data.certificate)
        return {"status": "renewed"}

    def mark_online(user: str, token: str) -> None:
        now = time.monotonic()
        for expired in [key for key, (_, until) in presence.items() if until <= now]:
            del presence[expired]
        presence[token] = (user, now + 25)

    @app.get("/v1/devices")
    async def devices(authorization: str | None = Header(default=None)):
        user, token = await authenticate(authorization)
        return await run_in_threadpool(app.state.store.devices, user, token)

    @app.post("/v1/devices/{identifier}/revoke")
    async def revoke(identifier: str, authorization: str | None = Header(default=None)):
        nonlocal permission_version
        user, token = await authenticate(authorization)
        if not await run_in_threadpool(
            app.state.store.revoke_device, user, token, identifier
        ):
            raise HTTPException(404, "Other session not found.")
        permission_version += 1
        from mesh.cloud.store import digest

        for key in list(presence):
            if digest(digest(key))[:20] == identifier:
                presence.pop(key, None)
        return {"status": "revoked"}

    @app.post("/v1/logout-others")
    async def logout_others(
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        user, token = await authenticate(authorization)
        await run_in_threadpool(app.state.store.revoke_others, user, token)
        nonlocal permission_version
        permission_version += 1
        return {"status": "revoked"}

    @app.post("/v1/logout")
    async def logout(
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        _, token = await authenticate(authorization)
        await run_in_threadpool(app.state.store.logout, token)
        presence.pop(token, None)
        nonlocal permission_version
        permission_version += 1
        return {"status": "logged_out"}

    @app.get("/v1/contacts")
    async def contacts(
        authorization: str | None = Header(default=None),
    ) -> list[dict[str, str]]:
        user, token = await authenticate(authorization, active=False)
        records = await run_in_threadpool(app.state.store.list_contacts, user)
        mark_online(user, token)
        online = {name for name, _ in presence.values()} | {
            sender for sender, _, _ in links
        }
        return [
            {
                **record,
                "presence": "online" if record["name"] in online else "offline",
            }
            if record["status"] == "accepted"
            else record
            for record in records
        ]

    @app.post("/v1/contacts/{peer}")
    async def action(
        peer: str, data: ContactAction, authorization: str | None = Header(default=None)
    ) -> dict[str, str]:
        user, _ = await authenticate(authorization)
        try:
            await run_in_threadpool(
                app.state.store.change_contact, user, name_of(peer), data.action
            )
        except StoreError as error:
            raise HTTPException(409, str(error)) from error
        nonlocal permission_version
        permission_version += 1
        return {"status": "ok"}

    @app.get("/v1/contacts/{peer}/certificate")
    async def certificate(
        peer: str, authorization: str | None = Header(default=None)
    ) -> dict[str, str]:
        user, _ = await authenticate(authorization, active=False)
        peer = name_of(peer)
        if not await run_in_threadpool(app.state.store.allowed, user, peer):
            raise HTTPException(403, "Contact unavailable")
        original = await run_in_threadpool(app.state.store.certificate, peer)
        current = await run_in_threadpool(app.state.store.renewal, peer)
        return {"certificate": original, "renewed": current or original}

    @app.websocket("/v1/relay/{peer}")
    async def relay(socket: WebSocket, peer: str) -> None:
        try:
            user, token = await authenticate(socket.headers.get("authorization"))
            peer = name_of(peer)
        except HTTPException:
            await socket.close(code=1008)
            return
        room = socket.query_params.get("room", "")
        if room and not re.fullmatch("[a-f0-9]{64}", room):
            await socket.close(code=1008)
            return
        key = (user, peer, room)
        reverse = (peer, user, room)

        # A single relay worker invalidates cached checks on logout or contact changes.
        checked_version = -1
        check_after = 0.0

        async def permitted(*, active: bool = False) -> bool:
            nonlocal checked_version, check_after
            now = time.monotonic()
            if now < check_after and checked_version == permission_version:
                return True
            # Repeat once if a contact change raced the database checks.
            for _ in range(2):
                version = permission_version
                if (
                    await run_in_threadpool(
                        app.state.store.authenticate, token, active=active
                    )
                    != user
                ):
                    return False
                if not await run_in_threadpool(app.state.store.allowed, user, peer):
                    return False
                if version == permission_version:
                    checked_version = version
                    check_after = now + 1
                    return True
            return False

        if (
            socket.headers.get("origin")
            or not await permitted()
            or len(links) >= MAX_CONNECTIONS
            or key in links
            or any(
                sender == user and (not room or active_room != room)
                for sender, _, active_room in links
            )
            or sum(sender == user for sender, _, _ in links) >= 7
        ):
            await socket.close(code=1008)
            return

        link = Link()
        links[key] = link
        try:
            await socket.accept()
            other = links.get(reverse)
            if other is not None:
                link.ready.set()
                other.ready.set()

            # A client may disconnect before the second peer arrives.
            join = asyncio.create_task(link.ready.wait())
            early = asyncio.create_task(socket.receive())
            try:
                done, _ = await asyncio.wait(
                    (join, early), timeout=90, return_when=asyncio.FIRST_COMPLETED
                )
                if join not in done or early in done:
                    return
            finally:
                for task in (join, early):
                    task.cancel()
                await asyncio.gather(join, early, return_exceptions=True)

            other = links.get(reverse)
            if other is None:
                return
            await socket.send_text("mesh-relay-v1")

            async def inbound() -> None:
                while True:
                    frame = await socket.receive()
                    if frame["type"] == "websocket.disconnect":
                        other.interrupted = frame.get("code") not in (1000, 1001)
                        return
                    data = frame.get("bytes")
                    if (
                        not data
                        or len(data) > LIMIT
                        or not await permitted(active=True)
                    ):
                        return
                    if links.get(reverse) is not other:
                        return
                    await asyncio.wait_for(other.queue.put(data), 5)

            async def outbound() -> None:
                while True:
                    try:
                        data = await asyncio.wait_for(link.queue.get(), 10)
                    except TimeoutError:
                        if not await permitted():
                            return
                        continue
                    if data is None or not await permitted(active=True):
                        return
                    await asyncio.wait_for(socket.send_bytes(data), 5)

            tasks = (asyncio.create_task(inbound()), asyncio.create_task(outbound()))
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except (WebSocketDisconnect, TimeoutError, OSError):
            pass
        finally:
            links.pop(key, None)
            remaining = links.get(reverse)
            if remaining is not None:
                if remaining.queue.full():
                    remaining.queue.get_nowait()
                remaining.queue.put_nowait(None)
            try:
                await socket.close(code=1012 if link.interrupted else 1000)
            except (RuntimeError, OSError):
                pass  # The ASGI connection may already be closed.

    from mesh.cloud.federation import install

    install(app, authenticate, name_of)
    from mesh.relay import mail

    mail.install(app, authenticate, name_of)
    return app


def main() -> None:
    uvicorn.run(
        "mesh.cloud.server:create_app",
        factory=True,
        host=os.getenv("MESH_CLOUD_BIND", "127.0.0.1"),
        port=int(os.getenv("MESH_CLOUD_PORT", os.getenv("PORT", "8765"))),
        workers=1,
        access_log=False,
        forwarded_allow_ips=os.getenv("MESH_CLOUD_TRUSTED_PROXIES", "127.0.0.1"),
        ws="websockets-sansio",
        ws_max_size=LIMIT,
        ws_max_queue=4,
        limit_concurrency=160,
    )
