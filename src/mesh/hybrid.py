"""Combine LAN and internet routes in one picker."""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace
from ipaddress import IPv4Address
from pathlib import Path
from tempfile import TemporaryDirectory

from mesh.accounts import Accounts
from mesh.chat import ChatError, host_context
from mesh.discovery import advertise_lan, local_addresses
from mesh.lobby import Connection, Device, listener, local_lobby, select_device
from mesh.offline import DIRECT_PORT, TAILSCALE_IPV4, is_local_address
from mesh.online import discover_tailnet_users, read_tailnet


def merge_routes(local: list[Device], internet: list[Device]) -> list[Device]:
    """Prefer LAN, and group routes only when they pin the same certificate."""
    routes: dict[str, list[Device]] = {}
    for device in local + internet:
        matching = routes.setdefault(device.fingerprint, [])
        if device not in matching:
            matching.append(device)
    return [
        replace(group[0], fallback_routes=tuple(group[1:])) for group in routes.values()
    ]


async def first_connection(
    incoming: list[asyncio.Future[Connection]],
) -> Connection:
    """Forward the first incoming connection from either ready listener."""
    ready, _ = await asyncio.wait(incoming, return_when=asyncio.FIRST_COMPLETED)
    for connection in incoming:
        if connection in ready:
            return connection.result()
    raise RuntimeError("No ready listener returned a connection.")


async def hybrid_lobby(
    accounts: Accounts, username: str, *, offline: bool = False
) -> None:
    """Keep local and internet discovery active independently."""
    addresses = [
        packed
        for packed in local_addresses()
        if is_local_address(IPv4Address(packed))
        and IPv4Address(packed) not in TAILSCALE_IPV4
    ]
    tailnet = None if offline else await asyncio.to_thread(read_tailnet)
    if not addresses and tailnet is None:
        await local_lobby(accounts, username)
        return

    # The same ephemeral certificate identifies this session on both routes.
    with TemporaryDirectory() as temporary:
        tls_identity = host_context(Path(temporary))

    async with AsyncExitStack() as stack:
        incoming: list[asyncio.Future[Connection]] = []
        discover_lan = None
        internet_port = None

        if addresses:
            async with AsyncExitStack() as lan_stack:
                try:
                    port, pin, lan_incoming = await lan_stack.enter_async_context(
                        listener(
                            "0.0.0.0",
                            username=username,
                            tls_identity=tls_identity,
                            allowed_local_ips=frozenset(
                                str(IPv4Address(ip)) for ip in addresses
                            )
                            if offline
                            else None,
                        )
                    )
                    discover_lan = await lan_stack.enter_async_context(
                        advertise_lan(username, addresses, port, pin)
                    )
                except (ChatError, OSError) as error:
                    print(f"LAN discovery unavailable: {error}", flush=True)
                else:
                    stack.push_async_callback(lan_stack.pop_all().aclose)
                    incoming.append(lan_incoming)

        if tailnet is not None:
            try:
                internet_port, _, internet_incoming = await stack.enter_async_context(
                    listener(
                        tailnet.address,
                        DIRECT_PORT,
                        username=username,
                        tls_identity=tls_identity,
                    )
                )
            except OSError as error:
                print(f"Tailscale listener unavailable: {error}", flush=True)
            else:
                incoming.append(internet_incoming)

        if not incoming:
            await local_lobby(accounts, username)
            return

        async def nearby() -> list[Device]:
            async def lan_routes() -> list[Device]:
                return await discover_lan() if discover_lan else []

            async def internet_routes() -> list[Device]:
                return (
                    await discover_tailnet_users(internet_port) if internet_port else []
                )

            local, internet = await asyncio.gather(lan_routes(), internet_routes())
            if offline:
                nearby_devices = []
                for device in local:
                    ips = tuple(
                        ip
                        for ip in device.addresses
                        if is_local_address(IPv4Address(ip))
                        and IPv4Address(ip) not in TAILSCALE_IPV4
                    )
                    if ips:
                        nearby_devices.append(replace(device, addresses=ips))
                return nearby_devices
            return merge_routes(local, internet)

        print(
            f"Signed in as {username}. LAN routes are preferred when available.",
            flush=True,
        )
        request = asyncio.create_task(first_connection(incoming))
        try:
            if discover_lan:
                await asyncio.wait([request], timeout=1)
            await select_device(
                nearby, request, online_username=username, internet_port=internet_port
            )
        finally:
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)
