"""Command-line entry point for Mesh."""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from getpass import getpass
from importlib.metadata import version
from socket import gethostname

from mesh.chat import ChatError, address, host, join
from mesh.config import config_dir
from mesh.identity import ProfileError, save_identity
from mesh.lobby import lobby


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mesh", description="Local-network messaging."
    )
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + version("mesh-lan")
    )
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="Find nearby devices and chat.")
    start.add_argument(
        "--name",
        default=gethostname().split(".")[0][:64] or "Mesh",
        help="Display name (default: device hostname).",
    )
    profile = commands.add_parser("profile", help="Set up this device's local profile.")
    profile.add_argument("--name", required=True, help="Display name for this device.")
    chat = commands.add_parser("chat", help="Start a private one-to-one chat.")
    chat.add_argument("--bind", default="127.0.0.1", help="This device's IPv4 address.")
    chat.add_argument(
        "--port", type=int, default=0, help="Listen port (default: automatic)."
    )
    commands.add_parser("join", help="Join a chat with an invite.")
    args = parser.parse_args(argv)

    if args.command in {"start", "chat", "join"}:
        try:
            if args.command == "start":
                identity = save_identity(config_dir(), args.name)
                asyncio.run(lobby(identity.name))
            elif args.command == "chat":
                if not 0 <= args.port <= 65535:
                    parser.error("the port must be between 0 and 65535")
                asyncio.run(host(address(args.bind), args.port))
            else:
                invite = (
                    getpass("Paste invite: ")
                    if sys.stdin.isatty()
                    else sys.stdin.readline()
                )
                asyncio.run(join(invite))
            return 0
        except KeyboardInterrupt:
            return 130
        except (
            ChatError,
            ProfileError,
            OSError,
            TimeoutError,
            ValueError,
            EOFError,
        ) as error:
            print(f"mesh: {error or 'Connection timed out.'}", file=sys.stderr)
            return 1

    try:
        identity = save_identity(config_dir(), args.name)
    except ProfileError as error:
        print(f"mesh: {error}", file=sys.stderr)
        return 1

    print(f"Device: {identity.name}")
    print(f"Peer ID: {identity.id}")
    return 0
