"""Bounded audio and image attachments. Never open a received file automatically."""

import base64
import io
import json
import wave
from pathlib import Path
from uuid import uuid4

from mesh.chat import ChatError

LIMIT = 192000


def record(seconds: int):
    if not 1 <= seconds <= 10:
        raise ChatError("Choose 1 to 10 seconds.")
    try:
        import sounddevice as audio

        with audio.RawInputStream(samplerate=8000, channels=1, dtype="int16") as stream:
            samples, overflow = stream.read(seconds * 8000)
            data = bytes(samples)
    except (ImportError, OSError, RuntimeError) as exc:
        raise ChatError("Check microphone and PortAudio.") from exc
    if overflow:
        raise ChatError("Recording interrupted.")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", ""))
        wav.writeframes(data)
    return output.getvalue()


def load(path):
    with Path(path).expanduser().open("rb") as stream:
        return stream.read(LIMIT + 1)


def preview(data):
    if data.startswith(b"RIFF"):
        with wave.open(io.BytesIO(data), "rb") as wav:
            return f"Voice · {wav.getnframes() / wav.getframerate():.1f}s"
    from PIL import Image

    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG")) as image:
        if image.width * image.height > 8000000:
            raise ChatError("Preview exceeds 8 megapixels.")
        image.thumbnail((36, 12))
        pixels = image.convert("L").tobytes()
        return "\n".join(
            "".join(
                " .:-=+*#%@"[pixels[y * image.width + x] * 9 // 255]
                for x in range(image.width)
            )
            for y in range(image.height)
        )


def chunks(data):
    if not 0 < len(data) <= LIMIT:
        raise ChatError("Media must be 1–192000 bytes.")
    key = uuid4().hex
    count = (len(data) + 2999) // 3000
    for index in range(count):
        part = base64.b64encode(data[index * 3000 : index * 3000 + 3000]).decode()
        yield json.dumps([key, index, count, part])


def latest(box, peer):
    parts = {}
    count = 0
    chosen = ""
    for row, kind, text in reversed(list(box.history(peer))):
        if kind != "media" or row["sender"] != peer:
            continue
        key, i, n, part = json.loads(text)
        if chosen and key != chosen:
            continue
        if count and n != count:
            raise ChatError("Invalid media.")
        chosen, count = key, n
        parts[i] = base64.b64decode(part, validate=True)
    if not count or len(parts) != count:
        raise ChatError("Media unavailable or downloading.")
    return b"".join(parts[i] for i in range(count))
