"""Command-line entry point for Mesh."""

import argparse
import asyncio
import sqlite3
import sys
from collections.abc import Sequence
from getpass import getpass
from importlib.metadata import version
from socket import gethostname

from mesh.accounts import AccountError, Accounts
from mesh.chat import ChatError, address, host, join
from mesh.config import config_dir
from mesh.identity import ProfileError, save_identity
from mesh.lobby import lobby, local_lobby


def read_password(prompt: str) -> str:
    if sys.stdin.isatty():
        return getpass(prompt)
    print(prompt, file=sys.stderr, flush=True)
    line = sys.stdin.readline()
    if not line:
        raise EOFError("Password input ended.")
    return line.rstrip("\r\n")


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
        help="Display name. Mesh prompts if omitted.",
    )
    start.add_argument("--lan", action="store_true", help="Use nearby LAN discovery.")
    commands.add_parser("register", help="Create a local Mesh account.")
    profile = commands.add_parser("profile", help="Set up this device's local profile.")
    profile.add_argument("--name", required=True, help="Display name for this device.")
    chat = commands.add_parser("chat", help="Start a private one-to-one chat.")
    chat.add_argument("--bind", default="127.0.0.1", help="This device's IPv4 address.")
    chat.add_argument(
        "--port", type=int, default=0, help="Listen port (default: automatic)."
    )
    commands.add_parser("join", help="Join a chat with an invite.")
    args = parser.parse_args(argv)

    if args.command in {"start", "register", "chat", "join"}:
        try:
            if args.command in {"start", "register"}:
                directory = config_dir()
                accounts = Accounts(directory)
                username = input("Username: ").strip()
                password = read_password("Password: ")
                if args.command == "register":
                    if password != read_password("Confirm password: "):
                        raise AccountError("Passwords do not match.")
                    accounts.register(username, password)
                    print("Account created. Run mesh start to sign in.")
                    return 0
                username = accounts.authenticate(username, password)
                del password
                default = gethostname().split(".")[0][:64] or "Mesh"
                name = (
                    args.name or input(f"Device name [{default}]: ").strip() or default
                )
                identity = save_identity(directory, name)
                if args.lan:
                    asyncio.run(lobby(identity.name))
                else:
                    asyncio.run(local_lobby(accounts, identity.name, username))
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
            AccountError,
            ChatError,
            sqlite3.Error,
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
