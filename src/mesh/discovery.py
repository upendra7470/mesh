"""Find running Mesh sessions on the LAN using multicast DNS."""

import asyncio
import ipaddress
from uuid import uuid4

import ifaddr
from zeroconf import IPVersion, ServiceInfo, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

from mesh.chat import ChatError
from mesh.lobby import Device, listener, select_device

SERVICE = "_mesh-chat._tcp.local."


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


async def lan_lobby(name: str) -> None:
    """Advertise our listener and let the lobby resolve other advertisements."""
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
