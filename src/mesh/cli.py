"""Command-line entry point for Mesh."""

import argparse
import sys
from collections.abc import Sequence
from importlib.metadata import version

from mesh.config import config_dir
from mesh.identity import ProfileError, save_identity


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mesh", description="Local-network messaging."
    )
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + version("mesh-lan")
    )
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="Set up this device's local profile.")
    start.add_argument("--name", required=True, help="Display name for this device.")
    args = parser.parse_args(argv)

    try:
        identity = save_identity(config_dir(), args.name)
    except ProfileError as error:
        print(f"mesh: {error}", file=sys.stderr)
        return 1

    print(f"Device: {identity.name}")
    print(f"Peer ID: {identity.id}")
    return 0
