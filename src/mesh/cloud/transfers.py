"""Bounded, sequential file transfers over verified Mesh sessions."""

import base64
import hashlib
import json
import tempfile
from pathlib import Path
from typing import Protocol


class Stream(Protocol):
    async def send(self, text: str) -> None: ...
    async def receive(self) -> str: ...


PREFIX = "mesh-transfer-v1:"
LIMIT = 64 * 1024 * 1024
CHUNK = 3000


async def send_file(path: Path, stream: Stream) -> None:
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
                print(f"Sent {sent}/{size} bytes", flush=True)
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
