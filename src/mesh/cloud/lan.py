"""Optional local path for TLS records. The relay keeps both directions ordered."""

import asyncio
import hashlib
import hmac
import os
from ipaddress import IPv4Address, IPv4Network

from mesh.chat import ChatError

REFERENCE = b"mesh-lan-1:"
PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def eligible(local: str, remote: str) -> bool:
    """Only try unicast neighbours on the same private /24."""
    try:
        a, b = IPv4Address(local), IPv4Address(remote)
    except ValueError:
        return False
    return (
        any(a in network for network in PRIVATE)
        and a.packed[:3] == b.packed[:3]
        and b.packed[-1] not in (0, 255)
    )


class LocalPath(asyncio.DatagramProtocol):
    def __init__(self):
        self.transport: asyncio.DatagramTransport | None = None
        self.peer: tuple[str, int] | None = None
        self.key = os.urandom(32)
        self.remote_key = b""
        self.records: dict[bytes, bytes] = {}
        self.waiting: dict[bytes, asyncio.Event] = {}
        self.cooldown = 0.0

    def close(self):
        if self.transport:
            self.transport.close()

    def datagram_received(self, data: bytes, addr: tuple[str, int]):
        if not self.transport or addr != self.peer or len(data) < 33:
            return
        mac, packet = data[:32], data[32:]
        if not hmac.compare_digest(mac, hmac.digest(self.key, packet, "sha256")):
            return
        if packet.startswith(b"A"):
            event = self.waiting.get(packet[1:])
            if event:
                event.set()
        elif (
            packet.startswith(b"D") and len(self.records) < 32 and len(packet) <= 16500
        ):
            record = packet[1:]
            token = hashlib.sha256(record).digest()
            self.records[token] = record
            self.emit(b"A" + token)

    def emit(self, packet: bytes):
        if self.transport and self.peer:
            self.transport.sendto(
                hmac.digest(self.remote_key, packet, "sha256") + packet, self.peer
            )

    async def route(self, record: bytes) -> bytes:
        """A lost datagram or ACK sends the complete record over the relay."""
        loop = asyncio.get_running_loop()
        if not self.peer or loop.time() < self.cooldown:
            return record
        token = hashlib.sha256(record).digest()
        event = self.waiting[token] = asyncio.Event()
        try:
            self.emit(b"D" + record)
            await asyncio.wait_for(event.wait(), 0.15)
            return REFERENCE + token
        except (TimeoutError, OSError):
            self.cooldown = loop.time() + 10
            return record
        finally:
            del self.waiting[token]

    def resolve(self, data: bytes) -> bytes:
        if data.startswith(REFERENCE):
            record = self.records.pop(data[len(REFERENCE) :], None)
            if record is None:
                raise ChatError("Missing encrypted LAN record.")
            return record
        self.records.pop(hashlib.sha256(data).digest(), None)
        return data

    async def offer(self, host: str) -> str:
        if not eligible(host, host):
            return "-"
        try:
            (
                self.transport,
                _,
            ) = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: self, local_addr=(host, 0)
            )
            port = self.transport.get_extra_info("sockname")[1]
            return f"{host} {port} {self.key.hex()}"
        except OSError:
            return "-"

    def accept(self, host: str, offer: str):
        if not self.transport or offer == "-":
            return
        ip, port, key = offer.split()
        if (
            eligible(host, ip)
            and 1024 <= int(port) <= 65535
            and len(bytes.fromhex(key)) == 32
        ):
            self.remote_key = bytes.fromhex(key)
            self.peer = (ip, int(port))
