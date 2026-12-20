"""Opt-in pairing between two independently administered Mesh relays."""

import asyncio
import hmac
import json
import os
import re
from contextlib import suppress

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool
from websockets.exceptions import WebSocketException

from mesh.cloud.client import server_url
from mesh.cloud.transport import open_relay


def install(app: FastAPI, authenticate, name_of):
    routes = json.loads(os.getenv("MESH_FEDERATION_ROUTES", "{}"))
    if secret := os.getenv("MESH_FEDERATION_KEY", ""):
        routes[""] = {"key": secret, "hub": os.getenv("MESH_FEDERATION_HUB", "")}
    used = set()
    for alias, route in routes.items():
        if alias and not re.fullmatch("[a-z0-9_-]{1,32}", alias):
            raise ValueError("Invalid federation alias")
        if route["key"] in used:
            raise ValueError("Use independent federation credentials")
        used.add(route["key"])
        install_route(
            app, authenticate, name_of, alias, route["key"], route.get("hub", "")
        )


def install_route(
    app: FastAPI, authenticate, name_of, alias: str, secret: str, partner: str
):
    prefix = "/v1/cross/" + (alias + "/" if alias else "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43,128}", secret):
        raise ValueError(
            "Use a random URL-safe federation key of at least 43 characters."
        )
    if partner:
        partner = server_url(partner).replace("http", "ws", 1)
    offers: dict[tuple[str, str, bool], tuple[WebSocket, asyncio.Event]] = {}
    waiting: dict[tuple[str, str, bool], asyncio.Future[WebSocket]] = {}
    active: set[tuple[str, bool]] = set()

    @app.websocket(prefix + "{peer}")
    async def cross(socket: WebSocket, peer: str):
        remote = socket.query_params.get("from")
        external = remote is not None
        header = socket.headers.get("authorization", "")
        token = ""
        try:
            peer = name_of(peer)
            if remote is not None:
                if partner or not hmac.compare_digest(
                    header.encode(), ("Bearer " + secret).encode()
                ):
                    raise HTTPException(403)
                user = name_of(remote)
            else:
                user, token = await authenticate(header)
            if (
                socket.headers.get("origin")
                or (user, external) in active
                or len(active) >= 64
            ):
                raise HTTPException(403)
        except HTTPException:
            await socket.close(code=1008)
            return

        async def check(active: bool):
            if (
                not external
                and await run_in_threadpool(
                    app.state.store.authenticate, token, active=active
                )
                != user
            ):
                raise ConnectionError("Session expired")

        async def watch():
            while True:
                await asyncio.sleep(5)
                await check(False)

        async def copy(read, write, *, local: bool):
            next_check = 0.0
            while True:
                frame = await read()
                if not isinstance(frame, bytes) or not 0 < len(frame) <= 16384:
                    raise ConnectionError("Invalid frame")
                now = asyncio.get_running_loop().time()
                if local and now >= next_check:
                    await check(True)
                    next_check = now + 1
                await asyncio.wait_for(write(frame), 5)

        async def route():
            if partner:
                async with open_relay(
                    f"{partner}{prefix}{peer}?from={user}", secret
                ) as upstream:
                    if await asyncio.wait_for(upstream.recv(), 95) != "mesh-relay-v1":
                        raise ConnectionError("Unknown partner")
                    await socket.send_text("mesh-relay-v1")
                    await race(
                        copy(socket.receive_bytes, upstream.send, local=True),
                        copy(upstream.recv, socket.send_bytes, local=False),
                    )
            else:
                other = waiting.get((peer, user, not external))
                if other is None or other.done():
                    future = asyncio.get_running_loop().create_future()
                    waiting[user, peer, external] = future
                    target = await asyncio.wait_for(future, 90)
                else:
                    # The first endpoint supplies its socket when both sides are ready.
                    target = offers[peer, user, not external][0]
                    other.set_result(socket)
                await socket.send_text("mesh-relay-v1")
                offers[user, peer, external][1].set()
                await asyncio.wait_for(offers[peer, user, not external][1].wait(), 5)
                await copy(socket.receive_bytes, target.send_bytes, local=True)

        key = (user, peer, external)
        active.add((user, external))
        offers[key] = (socket, asyncio.Event())
        try:
            await socket.accept()
            await race(route(), watch())
        except (
            OSError,
            WebSocketDisconnect,
            WebSocketException,
            RuntimeError,
            KeyError,
        ):
            pass
        finally:
            active.discard((user, external))
            waiting.pop(key, None)
            offers.pop(key, None)
            with suppress(RuntimeError, OSError):
                await socket.close()
            reverse = offers.get((peer, user, not external))
            if reverse:
                with suppress(RuntimeError, OSError):
                    await reverse[0].close()


async def race(*jobs):
    tasks = [asyncio.create_task(job) for job in jobs]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
