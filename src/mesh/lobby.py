"""Run the user picker, local presence, and chat approval."""

import asyncio
import re
import ssl
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from mesh.accounts import Accounts
from mesh.chat import (
    HANDSHAKE_TIMEOUT,
    MAX_MESSAGE,
    ChatError,
    close,
    connect,
    conversation,
    host_context,
    read_line,
    send_line,
    terminal_line,
)

PAIR_TIMEOUT = 60
PRESENCE_REFRESH_SECONDS = 4
PRESENCE_PROTOCOL = "mesh-presence/1"
CHAT_PROTOCOL = "mesh-chat/2"

# Asyncio gives us a reader for bytes coming in and a writer for bytes going out.
type Connection = tuple[asyncio.StreamReader, asyncio.StreamWriter]


@dataclass(frozen=True, slots=True)
class Device:
    """A running Mesh session that appears in the picker."""

    name: str
    addresses: tuple[str, ...]
    port: int
    fingerprint: str
    username: str | None = None
    fallback_routes: tuple["Device", ...] = ()


async def pair(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    key: asyncio.Task[str],
    sender: str = "Peer",
    *,
    introduce_as: str | None = None,
) -> None:
    """Ask both humans to approve the same TLS connection before chatting."""
    try:
        # Both ends of this TLS session get the same channel-binding bytes.
        binding = writer.get_extra_info("ssl_object").get_channel_binding("tls-unique")
        if not binding:
            raise ChatError("Could not create a verification code for this connection.")
        digest = sha256(b"mesh-chat verification v1" + binding).digest()
        code = int.from_bytes(digest[:8], "big") % 100_000_000
        print(f"Verification code: {code:08d}", flush=True)
        print(
            "Compare the code on both devices. If it matches, type y and press Enter.",
            flush=True,
        )
        try:
            if (await asyncio.wait_for(key, PAIR_TIMEOUT)).strip().lower() != "y":
                print("Chat declined.", flush=True)
                return
            await send_line(writer, b"approve")
            if await asyncio.wait_for(read_line(reader), PAIR_TIMEOUT) != b"approve":
                print("The other device declined the chat.", flush=True)
                return
        except TimeoutError:
            print("Chat approval timed out.", flush=True)
            return
        except ConnectionError:
            print("The other device disconnected during approval.", flush=True)
            return
        # Direct connections exchange names only after both humans approve.
        if introduce_as is not None:
            await send_line(writer, introduce_as.encode("ascii"))
            username = await asyncio.wait_for(read_line(reader), HANDSHAKE_TIMEOUT)
            if username is None or not re.fullmatch(rb"[A-Za-z0-9_-]{1,32}", username):
                raise ChatError("The other user did not send a valid username.")
            sender = username.decode("ascii")
        await conversation(reader, writer, sender)
    finally:
        if not key.done():
            key.cancel()
        await close(writer)


async def local_lobby(accounts: Accounts, username: str) -> None:
    """Find users in other terminals through the shared local SQLite store."""
    session = uuid4().hex
    async with listener("127.0.0.1") as (port, fingerprint, incoming):
        accounts.advertise(session, username, port, fingerprint)

        async def refresh_presence() -> None:
            while True:
                await asyncio.sleep(PRESENCE_REFRESH_SECONDS)
                accounts.advertise(session, username, port, fingerprint)

        async def nearby() -> list[Device]:
            return [
                Device(user, ("127.0.0.1",), peer_port, pin, user)
                for user, peer_port, pin in accounts.peers(session)
            ]

        heartbeat = asyncio.create_task(refresh_presence())
        try:
            print(f"Signed in as {username}.", flush=True)
            await select_device(nearby, incoming, local=(accounts, session))
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            accounts.remove(session)


@asynccontextmanager
async def listener(
    bind: str,
    port: int = 0,
    *,
    username: str | None = None,
    tls_identity: tuple[ssl.SSLContext, str] | None = None,
    allowed_local_ips: frozenset[str] | None = None,
) -> AsyncIterator[tuple[int, str, asyncio.Future[Connection]]]:
    """Open a TLS listener and hand the first connection to the lobby."""
    if tls_identity is None:
        with TemporaryDirectory() as temporary:
            context, fingerprint = host_context(Path(temporary))
    else:
        context, fingerprint = tls_identity

    incoming: asyncio.Future[Connection] = asyncio.get_running_loop().create_future()

    presence_tasks: set[asyncio.Task[None]] = set()
    if username is not None:
        context.set_alpn_protocols([PRESENCE_PROTOCOL, CHAT_PROTOCOL])

    async def announce(writer: asyncio.StreamWriter, name: str) -> None:
        try:
            await send_line(writer, name.encode("ascii"))
        except (OSError, TimeoutError):
            pass
        finally:
            await close(writer)

    def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if (
            allowed_local_ips is not None
            and writer.get_extra_info("sockname")[0] not in allowed_local_ips
        ):
            writer.close()
            return
        protocol = writer.get_extra_info("ssl_object").selected_alpn_protocol()
        if username is not None and protocol == PRESENCE_PROTOCOL:
            if len(presence_tasks) >= 16:
                writer.close()
                return
            task = asyncio.create_task(announce(writer, username))
            presence_tasks.add(task)
            task.add_done_callback(presence_tasks.discard)
        elif not incoming.done():
            incoming.set_result((reader, writer))
        else:
            writer.close()

    server = await asyncio.start_server(
        accept,
        bind,
        port,
        ssl=context,
        limit=MAX_MESSAGE,
        backlog=8,
        ssl_handshake_timeout=HANDSHAKE_TIMEOUT,
    )
    try:
        yield server.sockets[0].getsockname()[1], fingerprint, incoming
    finally:
        server.close()
        await asyncio.gather(*presence_tasks, return_exceptions=True)
        if incoming.done() and not incoming.cancelled():
            await close(incoming.result()[1])
        else:
            incoming.cancel()
        await server.wait_closed()


async def select_device(
    nearby: Callable[[], Awaitable[list[Device]]],
    incoming: asyncio.Future[Connection],
    *,
    local: tuple[Accounts, str] | None = None,
    online_username: str | None = None,
    internet_port: int | None = None,
) -> None:
    while True:
        devices = sorted(await nearby(), key=lambda device: device.name.lower())
        print(
            "\nOnline Mesh users"
            if local or online_username
            else "\nNearby Mesh users",
            flush=True,
        )
        for number, device in enumerate(devices, 1):
            location = "" if local else f" ({device.addresses[0]})"
            print(f"  {number}. {device.name}{location}", flush=True)
        if not devices:
            print(
                "  Nobody else is online. Run mesh start in another tab or on another device.",
                flush=True,
            )
        print("Enter a number to chat, Enter to refresh, or q to quit.", flush=True)
        key = asyncio.create_task(terminal_line())
        try:
            # A user can choose a contact while another terminal calls them.
            await asyncio.wait([key, incoming], return_when=asyncio.FIRST_COMPLETED)
            if incoming.done():
                reader, writer = incoming.result()
                sender = "Peer"
                if local is not None:
                    accounts, own_session = local
                    sender = await read_local_sender(reader, accounts, own_session)
                request = (
                    "Incoming chat request"
                    if sender == "Peer"
                    else f"Incoming chat request from {sender}"
                )
                print(f"\n{request}.", flush=True)
                if key.done():
                    key = asyncio.create_task(terminal_line())
                tls = writer.get_extra_info("ssl_object")
                local_port = writer.get_extra_info("sockname")[1]
                supports_names = (
                    tls.selected_alpn_protocol() == CHAT_PROTOCOL
                    or local_port == internet_port
                )
                await pair(
                    reader,
                    writer,
                    key,
                    sender,
                    introduce_as=online_username if supports_names else None,
                )
                return
            choice = key.result()
        finally:
            if not key.done():
                key.cancel()
        if not choice or choice.strip().lower() == "q":
            return
        choice = choice.strip()
        if not choice:
            continue
        if not choice.isascii() or not choice.isdecimal() or len(choice) > 3:
            print("Choose a listed user.")
            continue
        number = int(choice)
        if not 1 <= number <= len(devices):
            print("Choose a listed user.")
            continue
        device = devices[number - 1]
        local_session = local[1] if local else None
        if await dial_device(device, local_session, online_username):
            return
        print(f"Could not connect to {device.name}. Refresh and try again.", flush=True)


async def read_local_sender(
    reader: asyncio.StreamReader, accounts: Accounts, own_session: str
) -> str:
    """Look up the caller's session ID in the shared local account store."""
    introduction = await asyncio.wait_for(read_line(reader), HANDSHAKE_TIMEOUT)
    if introduction is None or not re.fullmatch(rb"[0-9a-f]{32}", introduction):
        raise ChatError("This chat request needs Mesh 0.5.0 or later on both tabs.")
    remote_session = introduction.decode("ascii")
    username = accounts.active_user(remote_session)
    if username is None or remote_session == own_session:
        raise ChatError("The other tab no longer has an active Mesh session.")
    return username


async def dial_device(
    device: Device, local_session: str | None, online_username: str | None
) -> bool:
    """Try the advertised addresses in order and stop once a connection opens."""
    for route in (device, *device.fallback_routes):
        for ip in route.addresses:
            try:
                reader, writer = await connect(
                    ip,
                    route.port,
                    route.fingerprint,
                    protocol=CHAT_PROTOCOL if online_username else None,
                )
            except (ChatError, OSError, TimeoutError):
                continue

            try:
                if local_session is not None:
                    await send_line(writer, local_session.encode("ascii"))
                tls = writer.get_extra_info("ssl_object")
                supports_names = (
                    route.username is not None
                    or tls.selected_alpn_protocol() == CHAT_PROTOCOL
                )
                print(f"Chat request sent to {device.name}.", flush=True)
                await pair(
                    reader,
                    writer,
                    asyncio.create_task(terminal_line()),
                    device.username or "Peer",
                    introduce_as=online_username if supports_names else None,
                )
            finally:
                await close(writer)
            return True
    return False
