"""Connect directly by IPv4 on a local link or a Tailscale network."""

import asyncio
from ipaddress import IPv4Address, IPv4Network

from mesh.chat import ChatError, address, close, connect, terminal_line
from mesh.discovery import local_addresses
from mesh.lobby import listener, pair

DIRECT_PORT = 8765
TAILSCALE_IPV4 = IPv4Network("100.64.0.0/10")


def offline_ip(value: str) -> str:
    """Accept addresses suitable for a private link or a two-terminal test."""
    ip = IPv4Address(address(value))
    if not is_local_address(ip):
        raise ValueError("Enter the local IPv4 address of the connected computer.")
    return str(ip)


def is_local_address(ip: IPv4Address) -> bool:
    return ip.is_private or ip.is_link_local or ip.is_loopback


def online_ip(value: str) -> str:
    """Require a Tailscale-range address for online mode."""
    ip = IPv4Address(address(value))
    if ip not in TAILSCALE_IPV4:
        raise ValueError("Enter the computer's Tailscale IPv4 address (100.x.x.x).")
    return str(ip)


async def direct_chat(
    username: str, peer: str | None, bind: str, port: int, *, command: str
) -> None:
    """Host or join directly, then reuse Mesh's normal verification and chat."""
    if peer is not None:
        try:
            reader, writer = await connect(peer, port, fingerprint=None)
        except (OSError, TimeoutError) as error:
            link = "Tailscale connection" if command == "online" else "direct link"
            raise ChatError(
                f"Could not reach {peer}:{port}. Check the {link} and start the host first."
            ) from error
        try:
            await pair(
                reader,
                writer,
                asyncio.create_task(terminal_line()),
                introduce_as=username,
            )
        finally:
            await close(writer)
        return

    addresses = [bind]
    if bind == "0.0.0.0":
        interfaces = [IPv4Address(ip) for ip in local_addresses()]
        addresses = [str(ip) for ip in interfaces if is_local_address(ip)]
    if not addresses:
        raise ChatError(
            "Connect the computers by hotspot or Ethernet, or use --bind 127.0.0.1 for two tabs."
        )
    async with listener(bind, port) as (actual_port, _fingerprint, incoming):
        for local_ip in addresses:
            print(
                f"On the other computer run: mesh {command} {local_ip} --port {actual_port}",
                flush=True,
            )
        print("Waiting for a direct connection…", flush=True)
        reader, writer = await incoming
        await pair(
            reader, writer, asyncio.create_task(terminal_line()), introduce_as=username
        )
