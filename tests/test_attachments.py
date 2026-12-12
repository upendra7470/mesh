import pytest

from mesh.cloud.attachments import LIMIT, decode_file, encode_file


def test_attachment_boundary(tmp_path):
    path = tmp_path / "sample.bin"
    path.write_bytes(b"\xff" * LIMIT)
    assert decode_file(encode_file(path)) == (path.name, path.read_bytes())
    path.write_bytes(b"x" * (LIMIT + 1))
    with pytest.raises(ValueError):
        encode_file(path)
