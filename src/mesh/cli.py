"""Command-line entry point for Mesh."""

import argparse
import asyncio
import sqlite3
import sys
from collections.abc import Sequence
from getpass import getpass
from importlib.metadata import version

from mesh.accounts import AccountError, Accounts
from mesh.chat import ChatError, address, host, join
from mesh.config import config_dir
from mesh.discovery import lan_lobby
from mesh.identity import ProfileError, save_identity
from mesh.lobby import local_lobby


def read_password(prompt: str) -> str:
    if sys.stdin.isatty():
        return getpass(prompt)
    print(prompt, file=sys.stderr, flush=True)
    line = sys.stdin.readline()
    if not line:
        raise EOFError("Password input ended.")
    return line.rstrip("\r\n")


def register_account() -> None:
    """Create one account in this computer's account store."""
    accounts = Accounts(config_dir())
    username = input("Username: ").strip()
    password = read_password("Password: ")
    if password != read_password("Confirm password: "):
        raise AccountError("Passwords do not match.")
    accounts.register(username, password)
    print("Account created. Run mesh start to sign in.")


def start_chat(lan: bool) -> None:
    """Sign in before making this session visible to other users."""
    accounts = Accounts(config_dir())
    username = input("Username: ").strip()
    username = accounts.authenticate(username, read_password("Password: "))
    if lan:
        asyncio.run(lan_lobby(username))
    else:
        asyncio.run(local_lobby(accounts, username))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mesh", description="Local-network messaging."
    )
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + version("mesh-lan")
    )
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="Sign in and find someone to chat with.")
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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Route the command and translate expected failures into shell exit codes."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        match args.command:
            case "register":
                register_account()
            case "start":
                start_chat(args.lan)
            case "chat":
                if not 0 <= args.port <= 65535:
                    parser.error("the port must be between 0 and 65535")
                asyncio.run(host(address(args.bind), args.port))
            case "join":
                invite = (
                    read_password("Paste invite: ")
                    if sys.stdin.isatty()
                    else sys.stdin.readline()
                )
                asyncio.run(join(invite))
            case "profile":
                identity = save_identity(config_dir(), args.name)
                print(f"Device: {identity.name}")
                print(f"Peer ID: {identity.id}")
    except KeyboardInterrupt:
        return 130
    except (
        AccountError,
        ChatError,
        ProfileError,
        sqlite3.Error,
        OSError,
        ValueError,
        EOFError,
    ) as error:
        print(f"mesh: {error or 'Connection timed out.'}", file=sys.stderr)
        return 1

    return 0
