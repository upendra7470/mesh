"""Small attachments carried inside the existing encrypted message limit."""

import base64
import json
from pathlib import Path

PREFIX = "mesh-attachment-v1:"
LIMIT = 2800


def encode_file(path: Path) -> str:
    with path.open("rb") as source:
        data = source.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("Attachment exceeds 2,800 bytes.")
    wire = PREFIX + json.dumps([path.name, base64.b64encode(data).decode()])
    if len(wire.encode()) > 4096:
        raise ValueError("Choose a shorter filename.")
    return wire


def decode_file(message: str) -> tuple[str, bytes]:
    name, payload = json.loads(message.removeprefix(PREFIX))
    if not isinstance(name, str) or not isinstance(payload, str):
        raise ValueError("Malformed attachment.")
    data = base64.b64decode(payload, validate=True)
    if len(data) > LIMIT:
        raise ValueError("Oversized attachment.")
    return name, data
