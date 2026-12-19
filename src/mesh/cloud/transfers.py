"""Bounded, sequential file transfers over verified Mesh sessions."""

import asyncio
import base64
import hashlib
import json
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from mesh.cloud.attachments import PREFIX as ATTACHMENT
from mesh.cloud.attachments import decode_file, encode_file
from mesh.cloud.delivery import Delivery
from mesh.cloud.transport import ESCAPE


class Stream(Protocol):
    async def send(self, text: str) -> None: ...
    async def receive(self) -> str: ...


PREFIX = "mesh-transfer-v1:"
LIMIT = 64 * 1024 * 1024
CHUNK = 3000


async def send_file(
    path: Path, stream: Stream, progress: Callable[[str], None] = print
) -> None:
    size = path.stat().st_size
    if not path.is_file() or not 0 < size <= LIMIT:
        raise ValueError("Choose a regular file from 1 byte to 64 MiB.")
    digest = hashlib.sha256()
    with path.open("rb") as source:
        await stream.send(PREFIX + json.dumps([path.name, size]))
        sent = 0
        while sent < size:
            data = source.read(min(CHUNK, size - sent))
            if not data:
                raise ValueError("The source changed during transfer.")
            digest.update(data)
            await stream.send(PREFIX + base64.b64encode(data).decode())
            sent += len(data)
            if sent == size or sent % (CHUNK * 128) == 0:
                progress(f"Sent {sent}/{size} bytes")
        await stream.send(PREFIX + digest.hexdigest())


def parse_header(header: str) -> tuple[str, int]:
    fields = json.loads(header.removeprefix(PREFIX))
    if not isinstance(fields, list) or len(fields) != 2:
        raise ValueError("Invalid transfer header.")
    name, size = fields
    if not isinstance(name, str) or type(size) is not int or not 0 < size <= LIMIT:
        raise ValueError("Invalid transfer metadata.")
    return name, size


async def receive_file(header: str, stream: Stream, target: Path) -> str:
    name, size = parse_header(header)
    digest = hashlib.sha256()
    received = 0
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent, delete=False
        ) as destination:
            temporary = Path(destination.name)
            while received < size:
                frame = await stream.receive()
                if not frame.startswith(PREFIX):
                    raise ValueError("File transfer interrupted.")
                data = base64.b64decode(frame[len(PREFIX) :], validate=True)
                if len(data) != min(CHUNK, size - received):
                    raise ValueError("Invalid chunk size.")
                digest.update(data)
                destination.write(data)
                received += len(data)
        if await stream.receive() != PREFIX + digest.hexdigest():
            raise ValueError("File integrity check failed.")
        temporary.replace(target)
        return name
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class Files:
    """Keep one verified download per conversation, shared by both interfaces."""

    def __init__(self, stream: Stream, folder: Path, notify: Callable[[str], None]):
        self.stream = stream
        self.notify = notify
        self.pending = folder / "verified"

    async def command(self, line: str) -> bool:
        command, space, argument = line.partition(" ")
        if command not in {"/send", "/file", "/save"} or not space:
            return False
        try:
            path = Path(argument).expanduser()
            if command == "/save":
                if not self.pending.exists():
                    self.notify("No pending attachment.")
                    return True
                with self.pending.open("rb") as source, path.open("xb") as target:
                    shutil.copyfileobj(source, target)
                self.pending.unlink()
                self.notify("Saved attachment.")
            elif command == "/file":
                if isinstance(self.stream, Delivery) and self.stream.stream.resume:
                    from mesh.cloud.resume import upload

                    await upload(path, self.stream, self.notify)
                else:
                    await send_file(path, self.stream, self.notify)
            else:
                await self.stream.send(encode_file(path))
                self.notify("Sent attachment.")
        except (TimeoutError, ConnectionError):
            raise
        except (ValueError, OSError) as error:
            self.notify(str(error))
        return True

    async def receive(self, message: str) -> str | None:
        if (
            isinstance(self.stream, Delivery)
            and self.stream.stream.resume
            and message.startswith("mesh-transfer-v2:")
        ):
            from mesh.cloud.resume import download

            async with asyncio.timeout(600):
                filename = await download(
                    message, self.stream, self.pending, self.notify
                )
        elif message.startswith(PREFIX):
            try:
                parse_header(message)
            except ValueError:
                return message
            async with asyncio.timeout(600):
                filename = await receive_file(message, self.stream, self.pending)
        elif message.startswith(ATTACHMENT):
            try:
                filename, data = decode_file(message)
            except (ValueError, TypeError):
                return message
            self.pending.write_bytes(data)
        else:
            return message.removeprefix(ESCAPE)
        self.notify(f"Verified file: {filename}. Use /save PATH.")
        return None
