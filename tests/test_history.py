from mesh.cloud.history import History


def test_encrypted_history(tmp_path):
    (tmp_path / "key.pem").write_bytes(b"test identity")
    history = History(tmp_path, "bob")
    history.append("You", "private text")
    assert b"private text" not in history.path.read_bytes()
    assert History(tmp_path, "bob").recent() == ["You: private text"]
    assert History(tmp_path, "alice").recent() == []
