"""Explicit cloud enrollment and encrypted chat. LAN accounts stay local."""

import asyncio
import hmac
import json
import os
import platform
import re
import socket
import sqlite3
import tempfile
from contextlib import ExitStack, closing
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from websockets.exceptions import (
    ConnectionClosed,
    ConnectionClosedError,
    WebSocketException,
)

from mesh.chat import ChatError, host_context, terminal_line
from mesh.cloud import transfers
from mesh.cloud.conversation import session_command, visible
from mesh.cloud.delivery import Delivery, Outbox
from mesh.cloud.history import History
from mesh.cloud.lan import LocalPath
from mesh.cloud.renewal import renew_if_due, validate_renewal
from mesh.cloud.transport import (
    EncryptedStream,
    escape_text,
    fingerprint,
    open_relay,
    peer_context,
)
from mesh.config import config_dir

NAME = re.compile(r"[a-z0-9_-]{1,32}", re.ASCII)


class NoRedirect(HTTPRedirectHandler):
    """Never forward bearer credentials or passwords to a redirected URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def normalize(raw: str) -> str:
    name = raw.strip().lower()
    if not NAME.fullmatch(name):
        raise ChatError(
            "Use a username with 1–32 letters, numbers, underscores, or hyphens."
        )
    return name


def server_url(raw: str) -> str:
    if not raw.isascii() or not raw.isprintable() or " " in raw:
        raise ChatError("Use a printable server origin without spaces.")
    parsed = urlsplit(raw)
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or not parsed.hostname
    ):
        raise ChatError("Configure a server origin such as https://mesh.example.")
    if parsed.scheme != "https" and (
        parsed.scheme != "http"
        or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
    ):
        raise ChatError(
            "Use HTTPS. Plain HTTP is available only on loopback for development."
        )
    return raw.rstrip("/")


class RelayUnavailable(ChatError):
    """The configured relay could not be reached."""


class RelayResponseError(ChatError):
    """The relay returned a usable HTTP error response."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class API:
    def __init__(self, origin: str) -> None:
        self.origin = server_url(origin)
        self.token = ""
        self.certificate = ""
        self.renewed = ""

    def call(self, path: str, payload: dict[str, str] | None = None):
        headers = {"Content-Type": "application/json"}
        if path == "login":
            headers["X-Mesh-Platform"] = platform.system()
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = Request(
            self.origin + "/v1/" + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers=headers,
        )
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(
                request, timeout=75 if path == "login" else 10
            ) as response:
                result = response.read(131_073)
                if len(result) > 131_072:
                    raise ChatError("Cloud response is too large.")
                return json.loads(result)
        except ValueError as error:
            raise RelayUnavailable("The relay returned an invalid response.") from error
        except HTTPError as error:
            if error.code in {502, 503, 504, 530}:
                raise RelayUnavailable(
                    f"Relay {self.origin} is unavailable (HTTP {error.code})."
                ) from error
            try:
                detail = json.loads(error.read(4096)).get("detail")
            except (ValueError, AttributeError):
                detail = None
            raise RelayResponseError(
                error.code,
                visible(detail)
                if isinstance(detail, str)
                else f"Cloud request failed ({error.code}).",
            ) from error
        except (URLError, TimeoutError, ConnectionError) as error:
            raise RelayUnavailable(f"Could not reach relay {self.origin}.") from error

    def login(self, name: str, password: str) -> None:
        result = self.call("login", {"username": name, "password": password})
        self.token = result["token"]
        self.certificate = result.get("certificate", "")
        self.renewed = result.get("renewed", self.certificate)

    def peer_certificate(self, peer: str) -> tuple[str, str]:
        data = self.call(f"contacts/{peer}/certificate")
        original = data["certificate"]
        current = data.get("renewed", original)
        if current != original:
            validate_renewal(original, current)
        return current, fingerprint(original)

    def logout(self) -> None:
        self.call("logout", {})
        self.token = ""


def identity_path(origin: str, name: str) -> Path:
    return (
        config_dir() / "cloud" / sha256(origin.encode()).hexdigest() / normalize(name)
    )


def identity(origin: str, name: str, *, create: bool = False) -> Path:
    root = identity_path(origin, name)
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not (root / "cert.pem").exists():
            host_context(root, valid_days=365)
            (root / "key.pem").chmod(0o600)
    if not (root / "cert.pem").is_file() or not (root / "key.pem").is_file():
        raise ChatError(
            "This device is missing the account identity. Run mesh cloud restore FILE with your encrypted backup."
        )
    return root


def account_identity(api: API, name: str) -> Path:
    """Reuse a local identity after a relay address changes, if the certificate matches."""
    if not api.certificate:
        return identity(api.origin, name)

    expected = fingerprint(api.certificate)
    for directory in (config_dir() / "cloud").glob(f"*/{normalize(name)}"):
        try:
            actual = fingerprint((directory / "cert.pem").read_text(encoding="ascii"))
        except (OSError, ValueError):
            continue
        if hmac.compare_digest(actual, expected) and (directory / "key.pem").is_file():
            renewed = renew_if_due(
                directory, api.certificate, api.renewed or api.certificate
            )
            if renewed:
                api.call("renew", {"certificate": renewed})
                api.renewed = renewed
            return directory
    raise ChatError(
        "This device is missing the account identity. Run mesh cloud restore FILE with your encrypted backup."
    )


class UnverifiedContact(ChatError):
    """The contact has no saved fingerprint on this device."""


def pin(directory: Path, peer: str, actual: str, expected: str | None = None) -> str:
    with closing(sqlite3.connect(directory / "contacts.sqlite3")) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS pins (peer TEXT PRIMARY KEY, fingerprint TEXT NOT NULL)"
        )
        row = db.execute(
            "SELECT fingerprint FROM pins WHERE peer = ?", (peer,)
        ).fetchone()
        if row and not hmac.compare_digest(actual, row[0]):
            raise ChatError("This contact's identity changed. Chat refused.")
        if expected is not None:
            expected = expected.lower().replace(":", "")
            if not re.fullmatch(r"[a-f0-9]{64}", expected) or not hmac.compare_digest(
                expected, actual
            ):
                raise ChatError(
                    "The fingerprint does not match the one supplied by the peer."
                )
            db.execute("INSERT OR IGNORE INTO pins VALUES (?, ?)", (peer, actual))
        elif row is None:
            raise UnverifiedContact("Verify this contact first with mesh cloud verify.")
    return actual


async def chat(
    api: API,
    name: str,
    peer: str,
    directory: Path,
    certificate: str,
    expected: str,
    *,
    tui: bool = False,
    verify_code: bool = False,
    identity_pin: str | None = None,
    federated: bool = False,
    route: str = "",
) -> None:
    # Both clients choose the same complementary TLS roles without a host command.
    server = name < peer
    remote_name = peer

    scheme, rest = api.origin.split("://", 1)
    url = ("wss" if scheme == "https" else "ws") + f"://{rest}/v1/relay/{peer}"
    if federated:
        prefix = normalize(route) + "/" if route else ""
        url = url.replace("/v1/relay/", "/v1/cross/" + prefix)
        peer = "@" + prefix + peer
        verify_code = True
    resources = ExitStack()
    try:
        async with open_relay(url, api.token) as websocket:
            print(f"Waiting for {peer} to open this conversation…", flush=True)
            if await asyncio.wait_for(websocket.recv(), 95) != "mesh-relay-v1":
                raise ChatError("Unexpected relay protocol.")
            if federated:
                await websocket.send(
                    json.dumps(
                        [api.certificate, api.renewed or api.certificate]
                    ).encode()
                )
                pair = json.loads(await asyncio.wait_for(websocket.recv(), 10))
                if (
                    not isinstance(pair, list)
                    or len(pair) != 2
                    or not all(isinstance(item, str) for item in pair)
                ):
                    raise ChatError("Invalid remote identity.")
                original, certificate = pair
                if original != certificate:
                    validate_renewal(original, certificate)
                identity_pin = fingerprint(original)
                expected = fingerprint(certificate)
                try:
                    pin(directory, peer, identity_pin)
                except UnverifiedContact:
                    pass
                server = fingerprint(api.certificate) < identity_pin
            context = peer_context(
                directory, certificate, server=server, local_pem=api.renewed
            )
            stream = EncryptedStream(websocket, context, server=server)
            await stream.handshake(expected)
            if federated:
                await stream.send("mesh-cross-1 " + name + " " + remote_name)
                if (
                    await asyncio.wait_for(stream.receive(), 10)
                    != "mesh-cross-1 " + remote_name + " " + name
                ):
                    raise ChatError("Unexpected federation participant.")
            if verify_code:
                print(f"Verification code: {stream.verification_code()}", flush=True)
                print(
                    "If both screens show the same code, type y and press Enter.",
                    flush=True,
                )
                if (await terminal_line()).strip().lower() != "y":
                    raise ChatError("Verification declined.")
                await stream.send("mesh-code-approved-v1")
                if (
                    await asyncio.wait_for(stream.receive(), 90)
                    != "mesh-code-approved-v1"
                ):
                    raise ChatError("The other person did not approve verification.")
                verified = identity_pin or expected
                pin(directory, peer, verified, verified)
            channel: EncryptedStream | Delivery = stream
            protocol = stream.tls.selected_alpn_protocol()
            if protocol in (
                "mesh-lan-delivery-1",
                "mesh-lan-delivery-2",
                "mesh-lan-delivery-3",
            ):
                local = LocalPath()
                resources.callback(local.close)
                host = websocket.local_address[0]
                await stream.send(await local.offer(host))
                local.accept(host, await asyncio.wait_for(stream.receive(), 10))
                stream.lan = local
            if protocol in (
                "mesh-delivery-3",
                "mesh-lan-delivery-3",
                "mesh-delivery-1",
                "mesh-lan-delivery-1",
                "mesh-delivery-2",
                "mesh-lan-delivery-2",
            ):
                stream.delivery = True
                stream.resume = protocol.endswith(("-2", "-3"))
                stream.actions = protocol.endswith("-3")
                channel = Delivery(
                    stream, Outbox(directory, peer, identity_pin or expected)
                )
            if tui:
                from mesh.cloud.tui import ChatBox

                box = ChatBox(peer, channel)
                await box.run_async()
                if box.interrupted:
                    raise RelayUnavailable("Chatbox disconnected.")
                return
            print(
                f"Verified encrypted chat with {peer}. Type /quit to leave.", flush=True
            )

            history = (
                History(directory, peer) if os.getenv("MESH_HISTORY") == "1" else None
            )
            if history:
                for entry in history.recent():
                    print(visible(entry))

            storage = tempfile.TemporaryDirectory()
            files = transfers.Files(
                channel, Path(storage.name), lambda msg: print(visible(msg), flush=True)
            )

            async def sending() -> None:
                if isinstance(channel, Delivery):
                    await channel.retry()
                while line := await terminal_line():
                    message = line.rstrip("\r\n")
                    if message == "/quit":
                        return
                    if await files.command(message):
                        continue
                    if message:
                        if len(message.encode()) > 4096:
                            print("Message exceeds 4,096 UTF-8 bytes.", flush=True)
                            continue
                        if isinstance(channel, Delivery):
                            if await channel.command(message):
                                continue
                            await channel.send_text(message)
                        else:
                            if session_command(message):
                                print(
                                    "This conversation requires an updated peer for message commands."
                                )
                                continue
                            await stream.send(escape_text(message))
                        if history:
                            history.append("You", message)

            async def receiving() -> None:
                while True:
                    message = await files.receive(await channel.receive())
                    if message is None:
                        continue
                    if history:
                        history.append(peer, message)
                    print(f"{peer}: {visible(message)}", flush=True)

            tasks = (asyncio.create_task(sending()), asyncio.create_task(receiving()))
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                storage.cleanup()
    except ConnectionClosedError as error:
        raise RelayUnavailable("Relay disconnected.") from error
    except ConnectionClosed:
        print("Cloud chat disconnected.", flush=True)
    except (ConnectionError, TimeoutError, socket.gaierror) as error:
        raise RelayUnavailable("Relay connection interrupted.") from error
    except (WebSocketException, OSError, ValueError) as error:
        raise ChatError(
            "Cloud chat failed. Check connectivity, contact approval, and peer identity."
        ) from error
    finally:
        resources.close()
