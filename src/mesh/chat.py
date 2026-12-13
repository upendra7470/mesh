"""Open TLS connections, frame messages, and run a terminal conversation."""

import asyncio
import hmac
import ipaddress
import re
import secrets
import ssl
import sys
from concurrent.futures import Future
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from typing import TextIO

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)
from cryptography.x509.oid import NameOID

MAX_MESSAGE = 4096
HANDSHAKE_TIMEOUT = 5


class ChatError(Exception):
    """An invitation or connection could not be used."""


def host_context(directory: Path, *, valid_days: int = 1) -> tuple[ssl.SSLContext, str]:
    """Create a temporary certificate and return its fingerprint for pinning."""
    key = ec.generate_private_key(ec.SECP256R1())
    identity = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Mesh chat")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(identity)
        .issuer_name(identity)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=valid_days))
        .sign(key, hashes.SHA256())
    )
    cert_file = directory / "cert.pem"
    key_file = directory / "key.pem"
    cert_file.write_bytes(certificate.public_bytes(Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(cert_file, key_file)
    return context, sha256(certificate.public_bytes(Encoding.DER)).hexdigest()


def address(value: str) -> str:
    parsed = ipaddress.IPv4Address(value)
    if (
        parsed.is_unspecified
        or parsed.is_multicast
        or parsed == ipaddress.IPv4Address("255.255.255.255")
    ):
        raise ValueError("Enter the device's specific IPv4 address.")
    return str(parsed)


async def read_line(reader: asyncio.StreamReader) -> bytes | None:
    """Read one newline-terminated frame. None means the connection closed."""
    try:
        line = await reader.readline()
    except ValueError as error:
        raise ChatError("The peer sent a message that was too long.") from error
    if not line:
        return None
    if not line.endswith(b"\n") or len(line) > MAX_MESSAGE + 1:
        raise ChatError("The peer sent an incomplete or oversized message.")
    return line[:-1]


async def send_line(writer: asyncio.StreamWriter, value: bytes) -> None:
    """Write one frame and give the transport time to handle backpressure."""
    writer.write(value + b"\n")
    await asyncio.wait_for(writer.drain(), HANDSHAKE_TIMEOUT)


# A cancelled prompt must leave its outstanding read for the next prompt.
_pending_read: tuple[TextIO, Future[str]] | None = None


def _read_line(source: TextIO, result: Future[str]) -> None:
    try:
        result.set_result(source.readline())
    except (OSError, ValueError):
        result.set_result("")


async def terminal_line() -> str:
    """Reuse the single blocking stdin read when a chat returns to the lobby."""
    global _pending_read
    if _pending_read is None or _pending_read[0] is not sys.stdin:
        result: Future[str] = Future()
        _pending_read = (sys.stdin, result)
        Thread(target=_read_line, args=_pending_read, daemon=True).start()
    _, result = _pending_read
    line = await asyncio.shield(asyncio.wrap_future(result))
    _pending_read = None
    return line


async def close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), 1)
    except (OSError, TimeoutError):
        pass


async def send_messages(writer: asyncio.StreamWriter, sender: str) -> None:
    while line := await terminal_line():
        message = line.rstrip("\r\n")
        if message == "/quit":
            return
        if message == "/help":
            print(
                "/who shows who you’re chatting with. /quit ends the chat.", flush=True
            )
            continue
        if message == "/who":
            print(f"Chatting with {sender}.", flush=True)
            continue
        if not message:
            continue
        data = message.encode("utf-8")
        if len(data) > MAX_MESSAGE:
            print(
                f"Message is too long. Keep it under {MAX_MESSAGE} bytes.",
                file=sys.stderr,
            )
            continue
        await send_line(writer, data)


async def receive_messages(reader: asyncio.StreamReader, sender: str) -> None:
    while (line := await read_line(reader)) is not None:
        message = line.decode("utf-8", errors="replace")
        safe_message = "".join(char if char.isprintable() else " " for char in message)
        label = sender if sender == "Peer" else f"[{datetime.now():%H:%M}] {sender}"
        print(f"{label}: {safe_message}", flush=True)
    print(f"{sender} disconnected.", flush=True)


async def conversation(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, sender: str = "Peer"
) -> None:
    # Either task can finish first: the local user can quit or the peer can leave.
    status = "Connected." if sender == "Peer" else f"Connected. Chatting with {sender}."
    print(
        f"{status} Type a message and press Enter. Use /help for commands.", flush=True
    )
    tasks = [
        asyncio.create_task(send_messages(writer, sender)),
        asyncio.create_task(receive_messages(reader, sender)),
    ]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except ConnectionError:
        print(f"{sender} disconnected.", flush=True)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await close(writer)


async def host(bind: str, port: int) -> None:
    """Create a manual invitation and accept one connection with its token."""
    with TemporaryDirectory() as temporary:
        context, fingerprint = host_context(Path(temporary))
    token = secrets.token_urlsafe(24).encode("ascii")
    connected: asyncio.Future[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = (
        asyncio.get_running_loop().create_future()
    )
    pending: set[asyncio.Task[None]] = set()

    async def authenticate(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        admitted = False
        try:
            supplied = await asyncio.wait_for(read_line(reader), HANDSHAKE_TIMEOUT)
            if (
                supplied is None
                or not hmac.compare_digest(supplied, token)
                or connected.done()
            ):
                return
            connected.set_result((reader, writer))
            admitted = True
        except (ChatError, OSError, TimeoutError):
            pass
        finally:
            if not admitted:
                await close(writer)

    def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if connected.done() or len(pending) >= 8:
            writer.close()
            return
        task = asyncio.create_task(authenticate(reader, writer))
        pending.add(task)
        task.add_done_callback(pending.discard)

    server = await asyncio.start_server(
        accept,
        bind,
        port,
        ssl=context,
        ssl_handshake_timeout=HANDSHAKE_TIMEOUT,
        limit=MAX_MESSAGE,
        backlog=8,
    )
    try:
        actual_port = server.sockets[0].getsockname()[1]
        print(
            f"Invite: {bind}:{actual_port}/{fingerprint}/{token.decode('ascii')}",
            flush=True,
        )
        print("Share the entire invite privately. Waiting for one peer…", flush=True)
        reader, writer = await connected
        server.close()
        try:
            await send_line(writer, b"ok")
            await conversation(reader, writer)
        finally:
            await close(writer)
    finally:
        server.close()
        tasks = list(pending)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await server.wait_closed()


async def join(invite: str) -> None:
    """Parse a manual invitation, verify its host, and present its token."""
    try:
        endpoint, fingerprint, token = invite.strip().split("/")
        ip, port_text = endpoint.split(":")
        ip, port = address(ip), int(port_text)
        if not 1 <= port <= 65535:
            raise ValueError
        if not re.fullmatch(r"[0-9a-f]{64}", fingerprint) or not re.fullmatch(
            r"[A-Za-z0-9_-]{32}", token
        ):
            raise ValueError
    except ValueError as error:
        raise ChatError("Paste the entire invite printed by the host.") from error

    reader, writer = await connect(ip, port, fingerprint)
    try:
        await send_line(writer, token.encode("ascii"))
        if await asyncio.wait_for(read_line(reader), HANDSHAKE_TIMEOUT) != b"ok":
            raise ChatError("The host declined this invite.")
        await conversation(reader, writer)
    finally:
        await close(writer)


async def connect(
    ip: str, port: int, fingerprint: str | None, *, protocol: str | None = None
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.check_hostname = False
    # Mesh uses self-signed certificates. Invite and discovery callers pin the
    # certificate. Direct offline callers compare the TLS session code instead.
    context.verify_mode = ssl.CERT_NONE
    if protocol:
        context.set_alpn_protocols([protocol])
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(ip, port, ssl=context, limit=MAX_MESSAGE),
        HANDSHAKE_TIMEOUT,
    )
    certificate = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    if not certificate or (
        fingerprint is not None
        and not hmac.compare_digest(sha256(certificate).hexdigest(), fingerprint)
    ):
        await close(writer)
        raise ChatError("The host certificate does not match the invite.")
    return reader, writer
