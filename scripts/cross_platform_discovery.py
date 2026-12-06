"""Find the named runner from the authenticated Tailscale peer list."""

import argparse
import json
import os
import subprocess
import time
from ipaddress import IPv4Address
from pathlib import Path

from mesh.offline import TAILSCALE_IPV4
from mesh.online import first_tailscale_ipv4


def addresses(status: dict, own_name: str, peer_name: str) -> tuple[str, str] | None:
    own = status.get("Self") or {}
    if status.get("BackendState") != "Running" or own.get("HostName") != own_name:
        return None
    bind = first_tailscale_ipv4(own.get("TailscaleIPs") or [])
    matches = [
        node
        for node in (status.get("Peer") or {}).values()
        if node.get("HostName") == peer_name and node.get("Online")
    ]
    if bind and len(matches) == 1:
        peer = first_tailscale_ipv4(matches[0].get("TailscaleIPs") or [])
        if peer and peer != bind:
            return bind, peer
    return None


def blocked_ranges(peer: IPv4Address) -> str:
    """Build the Windows block ranges around the one allowed Tailscale address."""
    start, end = TAILSCALE_IPV4.network_address, TAILSCALE_IPV4.broadcast_address
    ranges = []
    if peer > start:
        ranges.append(f"{start}-{peer - 1}")
    if peer < end:
        ranges.append(f"{peer + 1}-{end}")
    return ",".join(ranges)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tailscale")
    parser.add_argument("own_name")
    parser.add_argument("peer_name")
    args = parser.parse_args()
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            status = subprocess.run(
                [args.tailscale, "status", "--json"],
                capture_output=True,
                check=True,
                timeout=5,
            )
            endpoints = addresses(
                json.loads(status.stdout), args.own_name, args.peer_name
            )
        except (subprocess.SubprocessError, json.JSONDecodeError):
            endpoints = None
        if endpoints:
            bind, peer = endpoints
            with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as env:
                env.write(
                    f"MESH_BIND={bind}\nMESH_PEER={peer}\nMESH_BLOCKED={blocked_ranges(IPv4Address(peer))}\n"
                )
            print("Found the expected runner in the Tailscale peer list.")
            return
        time.sleep(2)
    raise SystemExit("Timed out waiting for the matching online Tailscale runner.")


if __name__ == "__main__":
    main()
