import asyncio
import json
import subprocess

import pytest

from mesh import online
from mesh.chat import close, connect
from mesh.lobby import listener


def test_read_tailnet_returns_only_online_peer_ipv4(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status = {
        "BackendState": "Running",
        "TailscaleIPs": ["fd7a:115c:a1e0::1", "100.64.0.1"],
        "Peer": {
            "first": {"Online": True, "TailscaleIPs": ["100.64.0.2"]},
            "second": {"Online": False, "TailscaleIPs": ["100.64.0.3"]},
            "third": {"Online": True, "TailscaleIPs": ["192.168.0.2"]},
        },
    }
    monkeypatch.setattr(online, "tailscale_command", lambda: "tailscale")
    monkeypatch.setattr(
        online.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            ["tailscale"], 0, stdout=json.dumps(status).encode()
        ),
    )
    assert online.read_tailnet() == online.Tailnet("100.64.0.1", ("100.64.0.2",))


def test_discover_user_without_triggering_chat() -> None:
    async def run() -> None:
        async with listener("127.0.0.1", username="chintu") as (port, pin, incoming):
            user = await online.discover_user("127.0.0.1", port)
            assert user is not None
            assert user.username == "chintu"
            assert user.fingerprint == pin
            assert not incoming.done()

            _, writer = await connect(user.addresses[0], user.port, user.fingerprint)
            try:
                await asyncio.wait_for(incoming, 5)
            finally:
                await close(writer)

    asyncio.run(run())
