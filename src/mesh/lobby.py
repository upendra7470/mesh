"""Discover Mesh devices over mDNS and verify chat sessions in person."""

import asyncio
import ipaddress
import re
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import ifaddr
from zeroconf import IPVersion, ServiceInfo, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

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

SERVICE = "_mesh-chat._tcp.local."
PAIR_TIMEOUT = 60


@dataclass(frozen=True, slots=True)
class Device:
    name: str
    addresses: tuple[str, ...]
    port: int
    fingerprint: str
    username: str | None = None


def local_addresses() -> list[bytes]:
    addresses = {
        ipaddress.IPv4Address(ip.ip)
        for adapter in ifaddr.get_adapters()
        for ip in adapter.ips
        if isinstance(ip.ip, str)
    }
    return [
        ip.packed
        for ip in sorted(addresses)
        if not (ip.is_loopback or ip.is_unspecified or ip.is_multicast)
    ]


async def resolve(zc: Zeroconf, service_name: str) -> Device | None:
    info = AsyncServiceInfo(SERVICE, service_name)
    if not await info.async_request(zc, 1200):
        return None
    name = (info.properties.get(b"name") or b"Mesh").decode("utf-8", errors="replace")
    name = "".join(char for char in name[:64] if char.isprintable()).strip()
    pin = (info.properties.get(b"pin") or b"").decode("ascii", errors="replace")
    addresses = tuple(info.parsed_addresses(IPVersion.V4Only))
    if not addresses or not info.port or len(pin) != 64:
        return None
    return Device(name or "Mesh", addresses, info.port, pin)


async def pair(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    key: asyncio.Task[str],
    sender: str = "Peer",
) -> None:
    try:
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
        if (await asyncio.wait_for(key, PAIR_TIMEOUT)).strip().lower() != "y":
            print("Chat declined.", flush=True)
            return
        await send_line(writer, b"approve")
        if await asyncio.wait_for(read_line(reader), PAIR_TIMEOUT) != b"approve":
            print("The other device declined the chat.", flush=True)
            return
        await conversation(reader, writer, sender)
    finally:
        if not key.done():
            key.cancel()
        await close(writer)


async def lobby(name: str) -> None:
    addresses = local_addresses()
    if not addresses:
        raise ChatError("Connect to a local network first.")
    instance = f"{uuid4().hex}.{SERVICE}"
    async with (
        listener("0.0.0.0") as (port, fingerprint, incoming),
        AsyncZeroconf(ip_version=IPVersion.V4Only) as discovery,
    ):
        services: set[str] = set()

        def changed(
            zeroconf: Zeroconf,
            service_type: str,
            name: str,
            state_change: ServiceStateChange,
        ) -> None:
            if name == instance:
                return
            if state_change is ServiceStateChange.Removed:
                services.discard(name)
            elif len(services) < 128:
                services.add(name)

        browser = AsyncServiceBrowser(discovery.zeroconf, SERVICE, handlers=[changed])
        try:
            await discovery.async_register_service(
                ServiceInfo(
                    SERVICE,
                    instance,
                    addresses=addresses,
                    port=port,
                    properties={
                        "name": name.encode("utf-8")[:240].decode(
                            "utf-8", errors="ignore"
                        ),
                        "pin": fingerprint,
                    },
                    server=f"{instance.split('.')[0]}.local.",
                )
            )
            print(f"Mesh is running as {name}. Scanning nearby devices…", flush=True)
            await asyncio.wait([incoming], timeout=1)

            async def nearby() -> list[Device]:
                results = await asyncio.gather(
                    *(resolve(discovery.zeroconf, item) for item in sorted(services))
                )
                return [device for device in results if device is not None]

            await select_device(nearby, incoming)
        finally:
            await browser.async_cancel()


async def local_lobby(accounts: Accounts, username: str) -> None:
    session = uuid4().hex
    async with listener("127.0.0.1") as (port, fingerprint, incoming):
        accounts.advertise(session, username, port, fingerprint)

        async def refresh_presence() -> None:
            while True:
                await asyncio.sleep(4)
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
async def listener(bind: str):
    with TemporaryDirectory() as temporary:
        context, fingerprint = host_context(Path(temporary))

    incoming: asyncio.Future[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = (
        asyncio.get_running_loop().create_future()
    )

    def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if not incoming.done():
            incoming.set_result((reader, writer))
        else:
            writer.close()

    server = await asyncio.start_server(
        accept,
        bind,
        0,
        ssl=context,
        limit=MAX_MESSAGE,
        backlog=8,
        ssl_handshake_timeout=HANDSHAKE_TIMEOUT,
    )
    try:
        yield server.sockets[0].getsockname()[1], fingerprint, incoming
    finally:
        server.close()
        if incoming.done() and not incoming.cancelled():
            await close(incoming.result()[1])
        else:
            incoming.cancel()
        await server.wait_closed()


async def select_device(
    nearby: Callable[[], Awaitable[list[Device]]],
    incoming: asyncio.Future[tuple[asyncio.StreamReader, asyncio.StreamWriter]],
    *,
    local: tuple[Accounts, str] | None = None,
) -> None:
    while True:
        devices = sorted(await nearby(), key=lambda device: device.name.lower())
        print("\nOnline Mesh users" if local else "\nNearby Mesh users", flush=True)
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
            await asyncio.wait([key, incoming], return_when=asyncio.FIRST_COMPLETED)
            if incoming.done():
                reader, writer = incoming.result()
                sender = "Peer"
                if local is not None:
                    accounts, own_session = local
                    introduction = await asyncio.wait_for(
                        read_line(reader), HANDSHAKE_TIMEOUT
                    )
                    if introduction is None or not re.fullmatch(
                        rb"[0-9a-f]{32}", introduction
                    ):
                        raise ChatError(
                            "This chat request needs Mesh 0.5.0 or later on both tabs."
                        )
                    remote_session = introduction.decode("ascii")
                    username = accounts.active_user(remote_session)
                    if username is None or remote_session == own_session:
                        raise ChatError(
                            "The other tab no longer has an active Mesh session."
                        )
                    sender = username
                request = (
                    "Incoming chat request"
                    if sender == "Peer"
                    else f"Incoming chat request from {sender}"
                )
                print(f"\n{request}.", flush=True)
                if key.done():
                    key = asyncio.create_task(terminal_line())
                await pair(reader, writer, key, sender)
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
        for ip in device.addresses:
            try:
                reader, writer = await connect(ip, device.port, device.fingerprint)
            except (ChatError, OSError, TimeoutError):
                continue
            try:
                if local is not None:
                    await send_line(writer, local[1].encode("ascii"))
                print(f"Chat request sent to {device.name}.", flush=True)
                await pair(
                    reader,
                    writer,
                    asyncio.create_task(terminal_line()),
                    device.username or "Peer",
                )
            finally:
                await close(writer)
            return
        print(f"Could not connect to {device.name}. Refresh and try again.", flush=True)
