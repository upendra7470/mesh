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
from mesh.offline import DIRECT_PORT, direct_chat, offline_ip, online_ip
from mesh.online import online_lobby, read_tailnet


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


def sign_in(accounts: Accounts) -> str:
    username = input("Username: ").strip()
    return accounts.authenticate(username, read_password("Password: "))


def start_chat(lan: bool, local: bool) -> None:
    """Sign in before making this session visible to other users."""
    accounts = Accounts(config_dir())
    username = sign_in(accounts)
    if lan:
        asyncio.run(lan_lobby(username))
        return
    tailnet = None if local else read_tailnet()
    if tailnet:
        asyncio.run(online_lobby(tailnet, username))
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
    location = start.add_mutually_exclusive_group()
    location.add_argument(
        "--lan", action="store_true", help="Use nearby LAN discovery."
    )
    location.add_argument(
        "--local", action="store_true", help="Chat in two tabs on this computer."
    )
    commands.add_parser("register", help="Create a local Mesh account.")
    profile = commands.add_parser("profile", help="Set up this device's local profile.")
    profile.add_argument("--name", required=True, help="Display name for this device.")
    chat = commands.add_parser("chat", help="Start a private one-to-one chat.")
    chat.add_argument("--bind", default="127.0.0.1", help="This device's IPv4 address.")
    chat.add_argument(
        "--port", type=int, default=0, help="Listen port (default: automatic)."
    )
    commands.add_parser("join", help="Join a chat with an invite.")
    for command, help_text in (
        ("offline", "Chat directly without internet or discovery."),
        ("online", "Chat across different networks through Tailscale."),
    ):
        direct = commands.add_parser(command, help=help_text)
        direct.add_argument(
            "peer", nargs="?", help="Host's IPv4 address. Omit to host."
        )
        direct.add_argument(
            "--bind", help="Local IPv4 address to listen on (host only)."
        )
        direct.add_argument(
            "--port",
            type=int,
            default=DIRECT_PORT,
            help="Use the same port on both ends.",
        )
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
                start_chat(args.lan, args.local)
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
            case "offline" | "online":
                if args.bind and args.peer:
                    parser.error("--bind is only used when hosting")
                if not 0 <= args.port <= 65535 or (args.peer and args.port == 0):
                    parser.error("use a port from 1 to 65535, or 0 to pick a host port")
                if args.command == "online" and not (args.peer or args.bind):
                    parser.error(
                        "to host online, run mesh online --bind YOUR_TAILSCALE_IP"
                    )
                parse_ip = online_ip if args.command == "online" else offline_ip
                endpoint = parse_ip(args.peer) if args.peer else None
                bind = parse_ip(args.bind) if args.bind else "0.0.0.0"
                username = sign_in(Accounts(config_dir()))
                asyncio.run(
                    direct_chat(
                        username, endpoint, bind, args.port, command=args.command
                    )
                )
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
