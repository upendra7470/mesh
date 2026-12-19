import asyncio

import pytest

from mesh.chat import ChatError
from mesh.cloud.lan import REFERENCE, LocalPath, eligible


def test_private_neighbours_only():
    assert eligible("192.168.1.2", "192.168.1.3")
    for address in ("192.168.2.1", "192.168.1.255", "127.0.0.1", "1.1.1.1", "::1"):
        assert not eligible("192.168.1.2", address)


def test_udp_shortcut_and_fallback():
    async def exchange():
        a, b = LocalPath(), LocalPath()
        loop = asyncio.get_running_loop()
        try:
            for src, dst in ((a, b), (b, a)):
                src.transport, _ = await loop.create_datagram_endpoint(
                    lambda src=src: src, local_addr=("127.0.0.1", 0)
                )
                dst.peer = src.transport.get_extra_info("sockname")
                dst.remote_key = src.key
            record = b"opaque encrypted TLS record"
            reference = await a.route(record)
            assert reference.startswith(REFERENCE)
            assert b.resolve(reference) == record
            with pytest.raises(ChatError):
                b.resolve(reference)
            a.remote_key = b"wrong"
            assert await a.route(record) == record
            assert not b.records
            a.cooldown = 0
            a.remote_key = b.key
            assert b.resolve(await a.route(record)) == record
        finally:
            a.close()
            b.close()

    asyncio.run(exchange())
