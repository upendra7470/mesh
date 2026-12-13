"""Explicit cloud enrollment and encrypted chat. LAN accounts stay local."""

import asyncio
import hmac
import json
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from websockets.exceptions import ConnectionClosed, WebSocketException

from mesh.chat import ChatError, host_context, terminal_line
from mesh.cloud import transfers
from mesh.cloud.attachments import PREFIX, decode_file, encode_file
from mesh.cloud.history import History
from mesh.cloud.transport import (
    ESCAPE,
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


def visible(text: str) -> str:
    """Keep remote terminal control sequences inert."""
    return "".join(char if char.isprintable() else " " for char in text)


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

    def call(self, path: str, payload: dict[str, str] | None = None):
        headers = {"Content-Type": "application/json"}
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
        except (URLError, TimeoutError) as error:
            raise RelayUnavailable(f"Could not reach relay {self.origin}.") from error

    def login(self, name: str, password: str) -> None:
        result = self.call("login", {"username": name, "password": password})
        self.token = result["token"]
        self.certificate = result.get("certificate", "")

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
) -> None:
    # Both clients choose the same complementary TLS roles without a host command.
    server = name < peer
    context = peer_context(directory, certificate, server=server)
    scheme, rest = api.origin.split("://", 1)
    url = ("wss" if scheme == "https" else "ws") + f"://{rest}/v1/relay/{peer}"
    try:
        async with open_relay(url, api.token) as websocket:
            print(f"Waiting for {peer} to open this conversation…", flush=True)
            if await asyncio.wait_for(websocket.recv(), 95) != "mesh-relay-v1":
                raise ChatError("Unexpected relay protocol.")
            stream = EncryptedStream(websocket, context, server=server)
            await stream.handshake(expected)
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
                pin(directory, peer, expected, expected)
            if tui:
                from mesh.cloud.tui import ChatBox

                await ChatBox(peer, stream).run_async()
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
            pending_path = Path(storage.name) / "verified"
            pending: bytes | None = None

            async def sending() -> None:
                nonlocal pending
                while line := await terminal_line():
                    message = line.rstrip("\r\n")
                    if message == "/quit":
                        return
                    if message.startswith("/save "):
                        if pending is None and not pending_path.exists():
                            print("No pending attachment.")
                            continue
                        try:
                            with Path(message[6:]).expanduser().open("xb") as target:
                                if pending is None:
                                    with pending_path.open("rb") as source:
                                        shutil.copyfileobj(source, target)
                                else:
                                    target.write(pending)
                            pending_path.unlink(missing_ok=True)
                            pending = None
                            print("Saved attachment.")
                        except OSError as error:
                            print(error)
                        continue
                    if message.startswith("/file "):
                        try:
                            await transfers.send_file(
                                Path(message[6:]).expanduser(), stream
                            )
                        except (OSError, ValueError) as error:
                            print(error)
                        continue
                    if message.startswith("/send "):
                        try:
                            await stream.send(
                                encode_file(Path(message[6:]).expanduser())
                            )
                            print("Sent attachment.")
                        except (OSError, ValueError) as error:
                            print(error)
                        continue
                    if message:
                        if len(message.encode()) > 4096:
                            print("Message exceeds 4,096 UTF-8 bytes.", flush=True)
                            continue
                        await stream.send(escape_text(message))
                        if history:
                            history.append("You", message)

            async def receiving() -> None:
                nonlocal pending
                while True:
                    message = await stream.receive()
                    if message.startswith(transfers.PREFIX):
                        try:
                            transfers.parse_header(message)
                        except ValueError:
                            # Older clients can send unescaped, ordinary text.
                            message = ESCAPE + message
                    if message.startswith(transfers.PREFIX):
                        async with asyncio.timeout(600):
                            filename = await transfers.receive_file(
                                message, stream, pending_path
                            )
                        pending = None
                        print(f"Verified file: {visible(filename)}. Use /save PATH.")
                        continue
                    if message.startswith(PREFIX):
                        try:
                            filename, pending = decode_file(message)
                            pending_path.unlink(missing_ok=True)
                        except (TypeError, ValueError):
                            pass  # Literal text from an older client.
                        else:
                            print(
                                f"Latest attachment: {visible(filename)} ({len(pending)} bytes). Use /save PATH."
                            )
                            continue
                    message = message.removeprefix(ESCAPE)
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
    except ConnectionClosed:
        print("Cloud chat disconnected.", flush=True)
    except (WebSocketException, OSError, ValueError) as error:
        raise ChatError(
            "Cloud chat failed. Check connectivity, contact approval, and peer identity."
        ) from error
