"""Small, live private rooms use one pinned TLS connection per contact."""

import asyncio
from contextlib import AsyncExitStack
from hashlib import sha256
from pathlib import Path

from websockets.exceptions import WebSocketException

from mesh.chat import ChatError, terminal_line
from mesh.cloud.client import API, normalize, pin, visible
from mesh.cloud.delivery import Outbox
from mesh.cloud.transport import EncryptedStream, fingerprint, open_relay, peer_context


async def connect_member(
    stack: AsyncExitStack, api: API, home: Path, name: str, peer: str, room: str
) -> EncryptedStream:
    certificate, original = await asyncio.to_thread(api.peer_certificate, peer)
    pin(home, peer, original)
    server = name < peer
    context = peer_context(home, certificate, server=server, local_pem=api.renewed)
    url = api.origin.replace("http", "ws", 1) + f"/v1/relay/{peer}?room={room}"
    socket = await stack.enter_async_context(open_relay(url, api.token))
    if await socket.recv() != "mesh-relay-v1":
        raise ChatError("Unexpected relay protocol.")
    stream = EncryptedStream(socket, context, server=server)
    await stream.handshake(fingerprint(certificate))
    await stream.send("mesh-room-1:" + room)
    if await stream.receive() != "mesh-room-1:" + room:
        raise ChatError("Room membership mismatch.")
    return stream


async def room_command(api: API, home: Path, name: str, line: str) -> None:
    action, *args = line.split()
    if not 3 <= len(args) <= 9:
        raise ChatError(
            "Use /room NAME USER1 USER2 with up to eight members including you."
        )
    title = normalize(args[0])
    roster = sorted({name, *(normalize(item) for item in args[1:])})
    if not 3 <= len(roster) <= 8:
        raise ChatError("Choose three to eight distinct members including you.")
    peers = [user for user in roster if user != name]
    invitation = "/room " + title + " " + " ".join(roster)
    if action == "/invite":
        for peer in peers:
            _, actual = await asyncio.to_thread(api.peer_certificate, peer)
            pin(home, peer, actual)
            Outbox(home, peer, actual).enqueue(
                "Join my private room with " + invitation
            )
            print(f"Invitation queued for {peer}.")
        print(invitation)
        return
    room = sha256(invitation.encode()).hexdigest()
    print(f"Waiting for {', '.join(peers)} in {title}…", flush=True)
    async with AsyncExitStack() as stack:

        async def join(peer: str):
            return await connect_member(stack, api, home, name, peer, room)

        async def display(peer: str, stream: EncryptedStream) -> None:
            while True:
                print(f"{peer}: {visible(await stream.receive())}", flush=True)

        async def send():
            while line := await terminal_line():
                text = line.rstrip("\r\n")
                if text == "/quit":
                    return
                if text and len(text.encode()) <= 4096:
                    await asyncio.gather(*(stream.send(text) for stream in streams))
                elif text:
                    print("Message exceeds 4,096 UTF-8 bytes.")

        tasks = []
        try:
            tasks = [asyncio.create_task(join(peer)) for peer in peers]
            async with asyncio.timeout(100):
                streams = await asyncio.gather(*tasks)
            print("Room ready. /quit to leave.", flush=True)
            tasks = [
                asyncio.create_task(display(peer, stream))
                for peer, stream in zip(peers, streams, strict=True)
            ]
            tasks.append(asyncio.create_task(send()))
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (WebSocketException, OSError, ValueError) as error:
            raise ChatError(
                "Room closed. All members must be online and mutually verified."
            ) from error
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                await asyncio.gather(task, return_exceptions=True)
