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
