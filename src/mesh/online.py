"""Find signed-in Mesh users on the current Tailscale network."""

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from hashlib import sha256
from ipaddress import IPv4Address
from pathlib import Path

from mesh.chat import ChatError, close, connect, read_line
from mesh.lobby import PRESENCE_PROTOCOL, Device, listener, select_device
from mesh.offline import DIRECT_PORT, TAILSCALE_IPV4

DISCOVERY_TIMEOUT = 3
MAX_PARALLEL_DISCOVERY = 16


@dataclass(frozen=True, slots=True)
class Tailnet:
    address: str
    peers: tuple[str, ...]


def tailscale_command() -> str | None:
    command = shutil.which("tailscale")
    if command:
        return command
    if sys.platform == "darwin":
        bundled = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
        if bundled.is_file():
            return str(bundled)
    return None


def first_tailscale_ipv4(addresses: list[str]) -> str | None:
    for address in addresses:
        try:
            ip = IPv4Address(address)
        except ValueError:
            continue
        if ip in TAILSCALE_IPV4:
            return str(ip)
    return None


def read_tailnet() -> Tailnet | None:
    """Use the installed Tailscale client as the source of known peer addresses."""
    command = tailscale_command()
    if command is None:
        return None

    try:
        result = subprocess.run(
            [command, "status", "--json"],
            env={**os.environ, "TAILSCALE_BE_CLI": "1"},
            capture_output=True,
            check=True,
            timeout=DISCOVERY_TIMEOUT,
        )
        status = json.loads(result.stdout)
        if status.get("BackendState") != "Running":
            return None
        own_address = first_tailscale_ipv4(status.get("TailscaleIPs") or [])
        if own_address is None:
            return None
        peers = set()
        for node in (status.get("Peer") or {}).values():
            address = first_tailscale_ipv4(node.get("TailscaleIPs") or [])
            if address and address != own_address and node.get("Online", True):
                peers.add(address)
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError):
        return None
    return Tailnet(own_address, tuple(sorted(peers)))


async def discover_user(ip: str, port: int) -> Device | None:
    """Query one known Tailscale peer for its public Mesh username."""
    try:
        async with asyncio.timeout(DISCOVERY_TIMEOUT):
            reader, writer = await connect(
                ip, port, fingerprint=None, protocol=PRESENCE_PROTOCOL
            )
            try:
                tls = writer.get_extra_info("ssl_object")
                if tls.selected_alpn_protocol() != PRESENCE_PROTOCOL:
                    return None
                username = await read_line(reader)
                if username is None or not re.fullmatch(
                    rb"[A-Za-z0-9_-]{1,32}", username
                ):
                    return None
                fingerprint = sha256(tls.getpeercert(binary_form=True)).hexdigest()
                name = username.decode("ascii")
                return Device(name, (ip,), port, fingerprint, name)
            finally:
                await close(writer)
    except (ChatError, OSError, TimeoutError):
        return None


async def online_lobby(tailnet: Tailnet, username: str) -> None:
    """Advertise presence and accept chat requests while looking up peers."""
    async with listener(tailnet.address, DIRECT_PORT, username=username) as (
        port,
        _,
        incoming,
    ):
        print(
            f"Signed in as {username}. Looking for Mesh users on Tailscale.", flush=True
        )
        limit = asyncio.Semaphore(MAX_PARALLEL_DISCOVERY)

        async def check_peer(ip: str) -> Device | None:
            async with limit:
                return await discover_user(ip, port)

        async def nearby() -> list[Device]:
            current = await asyncio.to_thread(read_tailnet)
            if current is None:
                return []
            results = await asyncio.gather(*(check_peer(ip) for ip in current.peers))
            return [device for device in results if device is not None]

        await select_device(nearby, incoming, online_username=username)
