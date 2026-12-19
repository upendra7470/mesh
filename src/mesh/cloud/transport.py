"""Carry standard, mutually authenticated TLS 1.3 inside a byte relay."""

import asyncio
import hmac
import os
import ssl
import struct
import tempfile
from hashlib import sha256
from pathlib import Path

from websockets.asyncio.client import ClientConnection, connect

from mesh.chat import ChatError
from mesh.cloud.lan import LocalPath

FRAME = struct.Struct("!I")
MAX_TEXT = 4096
ESCAPE = "\x00"


def escape_text(text: str) -> str:
    """Distinguish literal chat text from attachment and transfer frames."""
    if text.startswith(
        (ESCAPE, "mesh-transfer-v2:", "mesh-transfer-v1:", "mesh-attachment-v1:")
    ):
        return ESCAPE + text
    return text


def fingerprint(pem: str) -> str:
    return sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


def peer_context(
    directory: Path, peer_pem: str, *, server: bool, local_pem: str = ""
) -> ssl.SSLContext:
    context = ssl.SSLContext(
        ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT
    )
    protocols = ["mesh-delivery-3", "mesh-delivery-2", "mesh-delivery-1"]
    if os.getenv("MESH_LAN_HANDOFF") == "1":
        protocols[:0] = [
            "mesh-lan-delivery-3",
            "mesh-lan-delivery-2",
            "mesh-lan-delivery-1",
        ]
    context.set_alpn_protocols(protocols)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.check_hostname = (
        False  # Peer identity is checked against the pinned certificate.
    )
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cadata=peer_pem)
    if local_pem:
        with tempfile.TemporaryDirectory() as temp:
            leaf = Path(temp) / "current.pem"
            leaf.write_text(local_pem, encoding="ascii")
            context.load_cert_chain(leaf, directory / "key.pem")
    else:
        context.load_cert_chain(directory / "cert.pem", directory / "key.pem")
    if server:
        context.num_tickets = 0
    return context


class EncryptedStream:
    """Only TLS records cross the outer WebSocket connection."""

    def __init__(
        self, websocket: ClientConnection, context: ssl.SSLContext, *, server: bool
    ) -> None:
        self.websocket = websocket
        self.incoming = ssl.MemoryBIO()
        self.outgoing = ssl.MemoryBIO()
        self.tls = context.wrap_bio(self.incoming, self.outgoing, server_side=server)
        self.buffer = bytearray()
        self.lan: LocalPath | None = None
        self.delivery = False
        self.actions = False
        self.resume = False
        self.writing = asyncio.Lock()

    async def flush(self) -> None:
        while self.outgoing.pending:
            data = self.outgoing.read(16_384)
            await self.websocket.send(await self.lan.route(data) if self.lan else data)

    async def feed(self) -> None:
        data = await self.websocket.recv()
        if not isinstance(data, bytes) or not data:
            raise ChatError("Invalid relay frame.")
        self.incoming.write(self.lan.resolve(data) if self.lan else data)

    async def handshake(self, expected_pin: str) -> None:
        async with asyncio.timeout(20):
            while True:
                try:
                    self.tls.do_handshake()
                    break
                except ssl.SSLWantReadError:
                    await self.flush()
                    await self.feed()
            await self.flush()
        certificate = self.tls.getpeercert(binary_form=True)
        if not certificate or not hmac.compare_digest(
            sha256(certificate).hexdigest(), expected_pin
        ):
            raise ChatError(
                "The peer certificate does not match your saved fingerprint."
            )

    def verification_code(self) -> str:
        """Bind the displayed code to this particular TLS session."""
        binding = self.tls.get_channel_binding("tls-unique")
        if not binding:
            raise ChatError("Could not create a verification code.")
        digest = sha256(b"mesh-cloud verification v1" + binding).digest()
        return f"{int.from_bytes(digest[:8], 'big') % 100_000_000:08d}"

    async def send(self, text: str) -> None:
        data = text.encode()
        if (
            not 0
            < len(data)
            <= MAX_TEXT + (33 if self.delivery else int(text.startswith(ESCAPE)))
        ):
            raise ChatError("Messages must contain 1–4,096 UTF-8 bytes.")
        async with self.writing, asyncio.timeout(10):
            self.tls.write(FRAME.pack(len(data)) + data)
            await self.flush()

    async def receive(self) -> str:
        size = FRAME.unpack(await self.read_exactly(FRAME.size))[0]
        if not 0 < size <= MAX_TEXT + (33 if self.delivery else 1):
            raise ChatError("Invalid encrypted message length.")
        text = (await self.read_exactly(size)).decode()
        if not self.delivery and size > MAX_TEXT and not text.startswith(ESCAPE):
            raise ChatError("Invalid encrypted message length.")
        return text

    async def read_exactly(self, size: int) -> bytes:
        while len(self.buffer) < size:
            try:
                data = self.tls.read(size - len(self.buffer))
            except ssl.SSLWantReadError:
                await self.feed()
            else:
                if not data:
                    raise ChatError("The encrypted session closed.")
                self.buffer.extend(data)
        result = bytes(self.buffer[:size])
        del self.buffer[:size]
        return result


class RelayConnection(connect):
    """Keep authorization headers scoped to the configured relay."""

    def process_redirect(self, exc: Exception) -> Exception:
        return exc


def open_relay(url: str, token: str) -> RelayConnection:
    return RelayConnection(
        url,
        additional_headers={"Authorization": f"Bearer {token}"},
        proxy=None,
        max_size=16_384,
        max_queue=4,
        open_timeout=10,
        close_timeout=3,
    )
