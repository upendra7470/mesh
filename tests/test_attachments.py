import pytest

from mesh.cloud.attachments import LIMIT, decode_file, encode_file


def test_attachment_boundary(tmp_path):
    path = tmp_path / "sample.bin"
    path.write_bytes(b"\xff" * LIMIT)
    assert decode_file(encode_file(path)) == (path.name, path.read_bytes())
    path.write_bytes(b"x" * (LIMIT + 1))
    with pytest.raises(ValueError):
        encode_file(path)


def test_chunked_file_integrity(tmp_path):
    import asyncio

    from mesh.cloud.transfers import receive_file, send_file

    class Stream:
        def __init__(self):
            self.frames = []

        async def send(self, text):
            self.frames.append(text)

        async def receive(self):
            return self.frames.pop(0)

    async def run():
        source = tmp_path / "source"
        source.write_bytes(bytes(range(256)) * 100)
        target = tmp_path / "received"
        stream = Stream()
        await send_file(source, stream)
        await receive_file(await stream.receive(), stream, target)
        assert target.read_bytes() == source.read_bytes()
        await send_file(source, stream)
        stream.frames[-1] = "corrupt"
        with pytest.raises(ValueError, match="integrity"):
            await receive_file(await stream.receive(), stream, target)
        assert target.read_bytes() == source.read_bytes()

    asyncio.run(run())


def test_resume_after_disconnect(tmp_path):
    import asyncio
    import base64
    import hashlib
    import json
    from unittest.mock import AsyncMock

    import pytest

    from mesh.cloud.delivery import Delivery, Outbox
    from mesh.cloud.resume import HEADER, download
    from mesh.cloud.transfers import CHUNK, PREFIX

    (tmp_path / "key.pem").write_bytes(b"device")
    data = b"x" * CHUNK + b"last"
    frame = HEADER + json.dumps(["a", len(data), hashlib.sha256(data).hexdigest()])
    target = tmp_path / "verified"
    stream = AsyncMock()
    delivery = Delivery(stream, Outbox(tmp_path, "bob", "pin"))
    stream.receive.side_effect = [
        "F" + PREFIX + base64.b64encode(data[:CHUNK]).decode(),
        ConnectionError(),
    ]
    with pytest.raises(ConnectionError):
        asyncio.run(download(frame, delivery, target, print))
    assert not target.exists()
    assert data[:CHUNK] not in next(tmp_path.glob("*.partial")).read_bytes()
    stream.receive.side_effect = [
        "F" + PREFIX + base64.b64encode(data[CHUNK:]).decode()
    ]
    asyncio.run(download(frame, delivery, target, print))
    stream.send.assert_awaited_with("R" + str(CHUNK))
    assert target.read_bytes() == data
    assert not list(tmp_path.glob("*.partial"))
