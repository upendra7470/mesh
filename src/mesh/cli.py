"""Command-line entry point for Mesh."""

import argparse
import asyncio
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import suppress
from getpass import getpass
from importlib.metadata import version

from mesh.accounts import AccountError, Accounts
from mesh.chat import ChatError, address, host, join
from mesh.config import config_dir
from mesh.discovery import lan_lobby
from mesh.hybrid import hybrid_lobby
from mesh.identity import ProfileError, save_identity
from mesh.lobby import local_lobby
from mesh.offline import DIRECT_PORT, direct_chat, offline_ip, online_ip


def read_password(prompt: str) -> str:
    if sys.stdin.isatty():
        return getpass(prompt)
    print(prompt, file=sys.stderr, flush=True)
    line = sys.stdin.readline()
    if not line:
        raise EOFError("Password input ended.")
    return line.rstrip("\r\n")


def read_credentials() -> tuple[str, str]:
    return input("Username: ").strip().lower(), read_password("Password: ")


def register_account() -> None:
    accounts = Accounts(config_dir())
    username, password = read_credentials()
    if password != read_password("Confirm password: "):
        raise AccountError("Passwords do not match.")
    accounts.register(username, password)
    if len(password) < 12:
        print(
            "Local account created. The default relay requires 12–128 characters. "
            "Run mesh start to upgrade your password or mesh start --offline for local chat."
        )
    else:
        print("Account created. Run mesh start to sign in.")


def sign_in(accounts: Accounts) -> str:
    return accounts.authenticate(*read_credentials())


def start_chat(
    lan: bool, local: bool, offline: bool = False, *, inbox=False, remember=False
) -> None:
    accounts = Accounts(config_dir())
    if lan or local or offline:
        username = sign_in(accounts)
    else:
        from mesh.cloud.cli import DEFAULT_RELAY, configured_api

        api = configured_api()
        if api.origin != DEFAULT_RELAY:
            print(f"Signing in through {api.origin}")
        if inbox:
            from mesh.cloud.client import RelayUnavailable
            from mesh.core.session import resume

            with suppress(RelayUnavailable):
                if resume(api):
                    return
        username, password = read_credentials()
        local_login = False
        if accounts.exists(username):
            accounts.authenticate(username, password)
            local_login = True

        try:
            from mesh.cloud.cli import (
                account_identity,
                cloud_lobby,
                connect_account,
                save_relay,
            )
            from mesh.cloud.client import RelayResponseError, RelayUnavailable

            changed_address = False
            temporary_backup = False
            try:
                try:
                    connect_account(api, username, password, can_register=local_login)
                except RelayResponseError as error:
                    if not (
                        local_login
                        and error.status == 422
                        and str(error).startswith("Use a nonblank cloud password")
                        and sys.stdin.isatty()
                    ):
                        raise
                    print(error)
                    new = read_password(
                        f"New password for this device and {api.origin} (Enter for nearby only): "
                    )
                    if not new:
                        raise
                    if new != read_password("Confirm new password: "):
                        raise AccountError("Passwords do not match.")
                    from mesh.cloud.cli import register_on_relay

                    register_on_relay(api, username, new)
                    accounts.change_password(username, password, new)
                    print("Password updated. Use the new password next time.")
                    api.login(username, new)
                except RelayUnavailable as error:
                    from mesh.cloud.routes import choose_backup

                    if not sys.stdin.isatty():
                        raise
                    address = choose_backup(api.origin)
                    if not address and api.origin == DEFAULT_RELAY:
                        raise
                    print(error)
                    temporary_backup = bool(address)
                    if not address:
                        address = input(
                            "Paste the current relay address from your host, or press Enter for nearby chat: "
                        ).strip()
                    if not address:
                        raise
                    api = configured_api(address)
                    password = read_password(
                        f"Sign in to {api.origin} as {username} (Enter to cancel): "
                    )
                    if not password:
                        raise
                    if local_login and not temporary_backup:
                        accounts.authenticate(username, password)
                    connect_account(api, username, password, can_register=False)
                    changed_address = not temporary_backup
                account_identity(api, username)
                if changed_address:
                    save_relay(api.origin)
                if (
                    not temporary_backup
                    and not local_login
                    and not accounts.exists(username)
                ):
                    accounts.register(username, password)
                    local_login = True
            except (AccountError, ChatError):
                if api.token:
                    with suppress(ChatError):
                        api.logout()
                raise
        except ModuleNotFoundError as error:
            if not local_login:
                raise ChatError("Reinstall Mesh to sign in online.") from error
            print("Online messaging is unavailable. Looking for nearby users.")
        except (AccountError, ChatError) as error:
            if not local_login:
                raise
            print(f"Online sign-in unavailable ({error}). Looking for nearby users.")
        else:
            try:
                if inbox:
                    from mesh.core.session import launch

                    if launch(api, username, remember and not temporary_backup):
                        return
                if not asyncio.run(cloud_lobby(api, username, nearby=local_login)):
                    return
            finally:
                with suppress(ChatError):
                    if api.token:
                        api.logout()

    if lan:
        asyncio.run(lan_lobby(username))
    elif local:
        asyncio.run(local_lobby(accounts, username))
    elif offline:
        asyncio.run(hybrid_lobby(accounts, username, offline=True))
    else:
        asyncio.run(hybrid_lobby(accounts, username))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mesh",
        description="Sign in and chat with friends online or nearby.",
        epilog="For relay setup and account tools, run mesh cloud --help.",
    )
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + version("mesh-lan")
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    inbox = commands.add_parser("inbox", help="Open the encrypted inbox.")
    inbox.add_argument(
        "--remember",
        action="store_true",
        help="Save the expiring session in the system keychain.",
    )
    link = commands.add_parser("link", help="Show an encrypted identity QR code.")
    link.add_argument("--join", action="store_true", help="Restore a scanned identity.")
    commands.add_parser("doctor", help="Check installation and relay readiness.")
    commands.add_parser("logout", help="Sign out all online sessions for your account.")
    commands.add_parser(
        "update", help="Update the installed Mesh tool or standalone client."
    )
    start = commands.add_parser("start", help="Sign in and find someone to chat with.")
    location = start.add_mutually_exclusive_group()
    location.add_argument(
        "--lan", action="store_true", help="Use nearby LAN discovery."
    )
    location.add_argument(
        "--local", action="store_true", help="Chat in two tabs on this computer."
    )
    location.add_argument(
        "--offline",
        action="store_true",
        help="Find nearby users without using the relay.",
    )
    commands.add_parser("register", help="Create your Mesh account.")
    profile = commands.add_parser(
        "profile", description="Set up this device's local profile."
    )
    profile.add_argument("--name", required=True, help="Display name for this device.")
    chat = commands.add_parser("chat", description="Start a private one-to-one chat.")
    chat.add_argument("--bind", default="127.0.0.1", help="This device's IPv4 address.")
    chat.add_argument(
        "--port", type=int, default=0, help="Listen port (default: automatic)."
    )
    commands.add_parser("join", description="Join a chat with an invite.")
    cloud = commands.add_parser(
        "cloud", description="Relay setup and advanced account tools."
    )
    cloud.add_argument(
        "--server", help="HTTPS server origin (overrides MESH_CLOUD_URL)."
    )
    cloud.set_defaults(show_cloud_help=cloud.print_help)
    commands_cloud = cloud.add_subparsers(dest="action")
    commands_cloud.add_parser(
        "logout-others", help="Revoke other sessions for this account."
    )
    commands_cloud.add_parser("devices", help="List active logins.")
    commands_cloud.add_parser("revoke", help="Sign out one session.").add_argument("id")
    for action in ("backup", "restore"):
        recovery = commands_cloud.add_parser(
            action, help=f"{action.title()} an encrypted identity backup."
        )
        recovery.add_argument("file", metavar="FILE")
    commands_cloud.add_parser("start", help="Sign in and choose a contact.")
    commands_cloud.add_parser("register", help="Create a separate cloud account.")
    commands_cloud.add_parser(
        "contacts", help="List your contacts and incoming requests."
    )
    commands_cloud.add_parser("fingerprint", help="Show your identity fingerprint.")
    setup = commands_cloud.add_parser("config", help="Save a Mesh Cloud server origin.")
    setup.add_argument("origin")
    for action in ("request", "accept", "remove", "block", "unblock", "chat", "verify"):
        subcommand = commands_cloud.add_parser(action)
        subcommand.add_argument("peer")
        if action == "chat":
            subcommand.add_argument(
                "--tui",
                action="store_true",
                help="Open the interactive terminal chatbox.",
            )
        if action == "verify":
            subcommand.add_argument(
                "fingerprint", help="Full SHA-256 fingerprint from your peer."
            )
    for command, help_text in (
        ("offline", "Chat directly without internet or discovery."),
        ("online", "Chat across different networks through Tailscale."),
    ):
        direct = commands.add_parser(command, description=help_text)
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

    if args.command == "logout":
        args = parser.parse_args(["cloud", "logout-others"])
    if args.command is None:
        args = parser.parse_args(
            ["inbox" if sys.stdin.isatty() and sys.stdout.isatty() else "start"]
        )
    if args.command == "cloud" and args.action is None:
        args.show_cloud_help()
        return 0

    try:
        match args.command:
            case "inbox":
                start_chat(False, False, inbox=True, remember=args.remember)
            case "link":
                from mesh.security.link import link_device

                link_device(args.join)
            case "doctor":
                from mesh.doctor import diagnose

                return diagnose()
            case "update":
                from mesh.update import update

                return update()
            case "cloud":
                try:
                    from mesh.cloud.cli import run_cloud
                except ModuleNotFoundError as error:
                    raise ChatError("Reinstall Mesh to use cloud chat.") from error
                run_cloud(args)
            case "register":
                register_account()
            case "start":
                start_chat(args.lan, args.local, args.offline)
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
