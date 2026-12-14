import asyncio
from unittest.mock import AsyncMock

import pytest

from mesh.chat import ChatError
from mesh.cloud.delivery import Delivery, Outbox


def test_encrypted_outbox_scoped_and_bounded(tmp_path):
    (tmp_path / "key.pem").write_bytes(b"local key")
    box = Outbox(tmp_path, "alice", "pin")
    text = "తెలుగు🙂" * 10
    mid = box.enqueue(text)
    assert text.encode() not in box.path.read_bytes()
    assert Outbox(tmp_path, "alice", "new pin").pending() == []
    assert Outbox(tmp_path, "bob", "pin").pending() == []
    assert Outbox(tmp_path, "alice", "pin").pending() == [(mid, text)]
    with pytest.raises(ChatError):
        box.enqueue("🙂" * 1025)
    assert box.acknowledge(mid)
    assert not box.acknowledge(mid)
    assert box.pending() == []


def test_retry_duplicate_and_ack(tmp_path):
    (tmp_path / "key.pem").write_bytes(b"local key")
    box = Outbox(tmp_path, "bob", "pin")
    stream = AsyncMock()

    async def exchange():
        first = Delivery(stream, box)
        stream.send.side_effect = ConnectionError
        with pytest.raises(ConnectionError):
            await first.send_text("x" * 4096)
        mid, text = box.pending()[0]
        stream.send.side_effect = None
        second = Delivery(stream, box)
        await second.retry()
        stream.send.assert_awaited_with("M" + mid + text)
        incoming = "M" + "a" * 32 + "hi"
        stream.receive.side_effect = [
            incoming,
            incoming,
            "A" + mid,
            "Fmesh-transfer-v1:abc",
        ]
        assert await second.receive() == "hi"
        assert await second.receive() == "mesh-transfer-v1:abc"
        assert stream.send.await_count == 4
        assert box.pending() == []
        assert Outbox(tmp_path, "bob", "pin").received("a" * 32)

    asyncio.run(exchange())
