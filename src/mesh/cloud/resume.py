"""One encrypted partial download per verified contact."""

import asyncio
import base64
import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path

from cryptography.exceptions import InvalidTag

from mesh.cloud.delivery import Delivery
from mesh.cloud.transfers import CHUNK, LIMIT, PREFIX, parse_header

HEADER = "mesh-transfer-v2:"


async def upload(path: Path, channel: Delivery, notify: Callable[[str], None]):
    size = path.stat().st_size
    if not path.is_file() or not 0 < size <= LIMIT:
        raise ValueError("Choose a regular file from 1 byte to 64 MiB.")
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        channel.offset = asyncio.get_running_loop().create_future()
        await channel.send(HEADER + json.dumps([path.name, size, digest]))
        sent = await asyncio.wait_for(channel.offset, 30)
        if not 0 <= sent <= size or (sent != size and sent % CHUNK):
            raise ValueError("Invalid resume offset.")
        source.seek(sent)
        notify(f"Starting at {sent}/{size} bytes")
        while sent < size:
            data = source.read(min(CHUNK, size - sent))
            if not data:
                raise ValueError("Source changed during transfer.")
            await channel.send(PREFIX + base64.b64encode(data).decode())
            sent += len(data)
            if sent == size or sent % (CHUNK * 128) == 0:
                notify(f"Sent {sent}/{size} bytes")


async def download(
    frame: str, channel: Delivery, target: Path, notify: Callable[[str], None]
) -> str:
    name, size, digest = json.loads(frame[len(HEADER) :])
    parse_header(PREFIX + json.dumps([name, size]))
    if not isinstance(digest, str) or len(digest) != 64:
        raise ValueError("Invalid transfer digest.")
    box = channel.outbox
    contact = hashlib.sha256(box.contact.encode()).hexdigest()
    partial = box.path.parent / (contact + ".partial")
    temporary = target.with_suffix(".part")
    checksum = hashlib.sha256()
    offset = 0
    try:
        with temporary.open("wb") as output, partial.open("a+b") as cache:
            cache.seek(0)
            while offset < size:
                count = min(CHUNK, size - offset)
                packet = cache.read(count + 28)
                if len(packet) != count + 28:
                    break
                try:
                    data = box.cipher.decrypt(
                        packet[:12],
                        packet[12:],
                        f"partial:{contact}:{digest}:{offset}".encode(),
                    )
                except InvalidTag:
                    break
                output.write(data)
                checksum.update(data)
                offset += count
            cache.truncate(offset + 28 * ((offset + CHUNK - 1) // CHUNK))
            await channel.stream.send("R" + str(offset))
            while offset < size:
                message = await channel.receive()
                if not message.startswith(PREFIX):
                    raise ValueError("Interrupted file transfer.")
                data = base64.b64decode(message[len(PREFIX) :], validate=True)
                if len(data) != min(CHUNK, size - offset):
                    raise ValueError("Invalid file chunk.")
                nonce = os.urandom(12)
                cache.write(
                    nonce
                    + box.cipher.encrypt(
                        nonce, data, f"partial:{contact}:{digest}:{offset}".encode()
                    )
                )
                output.write(data)
                checksum.update(data)
                offset += len(data)
                if offset == size or offset % (CHUNK * 128) == 0:
                    notify(f"Received {offset}/{size} bytes")
        partial.unlink()
        if checksum.hexdigest() != digest:
            raise ValueError("File integrity check failed.")
        temporary.replace(target)
        return name
    finally:
        temporary.unlink(missing_ok=True)
