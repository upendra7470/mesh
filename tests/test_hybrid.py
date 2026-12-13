import asyncio
from pathlib import Path

import pytest

from mesh.chat import host_context
from mesh.hybrid import merge_routes
from mesh.lobby import CHAT_PROTOCOL, Device, dial_device, listener
from mesh.online import discover_user


def test_routes_group_by_certificate_and_prefer_lan() -> None:
    lan = Device("chintu", ("192.168.1.9",), 9001, "shared-pin")
    internet = Device("chintu", ("100.64.1.9",), 8765, "shared-pin", "chintu")
    other = Device("chintu", ("100.64.1.10",), 8765, "other-pin", "chintu")

    preferred, separate = merge_routes([lan], [internet, other])

    assert preferred.addresses == lan.addresses
    assert preferred.fallback_routes == (internet,)
    assert separate.fingerprint == other.fingerprint
    assert not separate.fallback_routes


def test_dial_falls_back_when_preferred_certificate_no_longer_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def read_no_input() -> str:
        return ""

    async def run() -> None:
        shared_identity = host_context(tmp_path)
        async with (
            listener("127.0.0.1", username="chintu") as (stale_port, _, stale),
            listener("127.0.0.1", username="chintu", tls_identity=shared_identity) as (
                internet_port,
                pin,
                incoming,
            ),
        ):
            internet = await discover_user("127.0.0.1", internet_port)
            assert internet is not None
            stale_lan = Device("chintu", ("127.0.0.1",), stale_port, pin)
            (device,) = merge_routes([stale_lan], [internet])

            async def check_pair(reader, writer, key, sender, *, introduce_as):
                _, receiving_writer = await asyncio.wait_for(incoming, 5)
                assert writer.get_extra_info("peername")[1] == internet_port
                assert (
                    receiving_writer.get_extra_info(
                        "ssl_object"
                    ).selected_alpn_protocol()
                    == CHAT_PROTOCOL
                )
                assert sender == "Peer"
                assert introduce_as == "upendra"
                await key

            monkeypatch.setattr("mesh.lobby.pair", check_pair)
            monkeypatch.setattr("mesh.lobby.terminal_line", read_no_input)
            assert await dial_device(device, None, "upendra")
            assert stale.done()

    asyncio.run(run())


def test_offline_never_reads_tailnet(tmp_path, monkeypatch):
    from mesh import hybrid
    from mesh.accounts import Accounts

    monkeypatch.setattr(hybrid, "local_addresses", lambda: [bytes([100, 64, 1, 1])])
    monkeypatch.setattr(
        hybrid, "read_tailnet", lambda: pytest.fail("attempted Tailscale")
    )
    calls = []

    async def local(accounts, username):
        calls.append(username)

    monkeypatch.setattr(hybrid, "local_lobby", local)
    asyncio.run(hybrid.hybrid_lobby(Accounts(tmp_path), "alice", offline=True))
    assert calls == ["alice"]
