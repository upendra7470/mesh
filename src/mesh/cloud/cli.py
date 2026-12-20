"""Cloud subcommands loaded only when the optional client is installed."""

import asyncio
import os
from argparse import Namespace
from contextlib import contextmanager, suppress
from pathlib import Path

from mesh.chat import ChatError, terminal_line
from mesh.cli import read_password
from mesh.cloud.client import (
    API,
    RelayResponseError,
    RelayUnavailable,
    UnverifiedContact,
    account_identity,
    chat,
    identity,
    normalize,
    pin,
    server_url,
    visible,
)
from mesh.cloud.delivery import Outbox
from mesh.cloud.transport import fingerprint
from mesh.config import config_dir

DEFAULT_RELAY = "https://mesh-relay-8eem.onrender.com"


@contextmanager
def signed_in(api: API, name: str, password: str):
    api.login(name, password)
    try:
        yield
    finally:
        with suppress(ChatError, OSError):
            api.logout()


def configured_api(override: str | None = None) -> API:
    config = config_dir() / "cloud-server"
    origin = override or os.getenv("MESH_CLOUD_URL")
    if not origin and config.is_file():
        origin = config.read_text(encoding="utf-8").strip()
    return API(origin or DEFAULT_RELAY)


def register_on_relay(api: API, name: str, password: str) -> None:
    if not password.strip() or len(password) > 128:
        raise ChatError("Use a nonblank password of up to 128 characters.")
    directory = identity(api.origin, name, create=True)
    certificate = (directory / "cert.pem").read_text(encoding="ascii")
    api.call(
        "register", {"username": name, "password": password, "certificate": certificate}
    )


def connect_account(api: API, name: str, password: str, *, can_register: bool) -> None:
    """Link a locally authenticated account, or sign in to an existing account."""
    try:
        api.login(name, password)
    except RelayResponseError as error:
        if error.status != 401 or not can_register:
            raise
        register_on_relay(api, name, password)
        api.login(name, password)


def save_relay(origin: str) -> None:
    config = config_dir() / "cloud-server"
    config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    config.write_text(origin, encoding="utf-8")


def run_cloud(args: Namespace) -> None:
    if args.action == "config":
        origin = server_url(args.origin)
        save_relay(origin)
        print(f"Mesh Cloud server: {origin}")
        return

    api = configured_api(args.server)
    if api is None:
        raise ChatError("Set a relay with mesh cloud config https://your-server first.")
    name = normalize(input("Cloud username: "))
    if args.action == "fingerprint":
        directory = identity(api.origin, name)
        print(fingerprint((directory / "cert.pem").read_text(encoding="ascii")))
        return
    password = read_password("Cloud password: ")
    if args.action == "register":
        if password != read_password("Confirm password: "):
            raise ChatError("Passwords do not match.")
        register_on_relay(api, name, password)
        print("Cloud account created. Your LAN account remains separate.")
        return

    with signed_in(api, name, password):
        if args.action == "devices":
            from datetime import datetime

            for item in api.call("devices"):
                when = datetime.fromtimestamp(item["login"])
                label = "current" if item["current"] else item["id"]
                print(visible(f"{label} · {item['device']} · {when:%Y-%m-%d %H:%M}"))
            return
        if args.action == "revoke":
            if len(args.id) != 20 or any(c not in "0123456789abcdef" for c in args.id):
                raise ChatError("Use a session ID from mesh cloud devices.")
            api.call(f"devices/{args.id}/revoke", {})
            print("Session revoked.")
            return
        if args.action in {"backup", "restore"}:
            from mesh.cloud.recovery import backup, restore

            path = Path(args.file).expanduser()
            secret = read_password("Backup passphrase: ")
            if args.action == "backup":
                if secret != read_password("Confirm backup passphrase: "):
                    raise ChatError("Backup passphrases do not match.")
                backup(api, name, path, secret)
                print(
                    "Encrypted identity backup saved. Keep the passphrase separately."
                )
            else:
                restore(api, name, path, secret)
                print(
                    "Identity restored. Run mesh start and verify your contacts again."
                )
            return
        if args.action == "start":
            asyncio.run(cloud_lobby(api, name))
            return
        if args.action == "logout-others":
            api.call("logout-others", {})
            print("Other sessions revoked.")
            return
        if args.action == "contacts":
            for record in api.call("contacts"):
                name_label = visible(record["name"])
                status = visible(record.get("presence", record["status"]))
                print(f"{name_label} · {status}")
            return
        peer = normalize(args.peer)
        if args.action in {"request", "accept", "remove", "block", "unblock"}:
            api.call(f"contacts/{peer}", {"action": args.action})
            print(f"Contact action complete: {args.action} {peer}")
            return

        directory = account_identity(api, name)
        certificate, actual = api.peer_certificate(peer)
        if args.action == "verify":
            pin(directory, peer, actual, args.fingerprint)
            print(f"Saved verified identity for {peer}.")
        else:
            expected = pin(directory, peer, actual)
            asyncio.run(
                chat(
                    api,
                    name,
                    peer,
                    directory,
                    certificate,
                    fingerprint(certificate),
                    identity_pin=expected,
                    tui=args.tui,
                )
            )


async def load_contacts(api: API) -> list[dict[str, str]]:
    """Retry safe reads. Authentication failures must return to sign-in."""
    for delay in (1, 2, 4, 0):
        try:
            records = await asyncio.to_thread(api.call, "contacts")
            return sorted(records, key=lambda record: record["name"])
        except RelayUnavailable:
            if not delay:
                raise
            print(f"Connection interrupted. Retrying in {delay}s…", flush=True)
            await asyncio.sleep(delay)
    raise RelayUnavailable("Relay unavailable.")


async def cloud_lobby(api: API, name: str, *, nearby: bool = False) -> bool:
    directory = account_identity(api, name)
    print(f"Signed in as {name}.")
    previous = None
    while True:
        try:
            records = await load_contacts(api)
        except RelayUnavailable:
            if not nearby:
                raise
            print("Relay unavailable. Switching to nearby chat.")
            return True
        if records != previous:
            online = sum(record.get("presence") == "online" for record in records)
            print(f"\nContacts · {online} online")
            if not records:
                print("Type a friend's username to send your first request.")
            for index, record in enumerate(records, 1):
                status = record.get("presence", record["status"])
                print(f"  {index}. {visible(record['name'])} ({visible(status)})")
            previous = records
        options = " /nearby for nearby users." if nearby else ""
        print(
            f"Choose a number or username. /box NAME for chatbox. /queue NAME TEXT to send later. /quit to exit.{options}",
            flush=True,
        )
        key = asyncio.create_task(terminal_line())
        try:
            current = records
            while not (await asyncio.wait({key}, timeout=5))[0]:
                refresh = asyncio.create_task(load_contacts(api))
                try:
                    await asyncio.wait(
                        {key, refresh}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if key.done():
                        break
                    updated = await refresh
                except RelayUnavailable:
                    if not nearby:
                        raise
                    print("Relay unavailable. Switching to nearby chat.")
                    return True
                finally:
                    refresh.cancel()
                    await asyncio.gather(refresh, return_exceptions=True)
                if updated != current:
                    print(
                        "\nContact list updated. Press Enter to refresh, or type a username.",
                        flush=True,
                    )
                    for contact in updated:
                        status = contact.get("presence", contact["status"])
                        print(
                            f"  {visible(contact['name'])} ({visible(status)})",
                            flush=True,
                        )
                    current = updated
            records_by_name = {item["name"]: item for item in current}
            line = await key
        finally:
            key.cancel()
        selection = line.strip()
        if nearby and selection == "/nearby":
            return True
        if not line or selection == "/quit":
            return False
        if not selection:
            previous = None
            continue

        try:
            if selection.startswith("/cross "):
                target, _, route = selection[7:].partition("@")
                peer = normalize(target)
                await chat(
                    api, name, peer, directory, "", "", federated=True, route=route
                )
                continue
            if selection.startswith(("/room ", "/invite ")):
                from mesh.cloud.rooms import room_command

                await room_command(api, directory, name, selection)
                continue
            if selection.startswith("/queue "):
                user, _, text = selection[7:].partition(" ")
                peer = normalize(user.removeprefix("@"))
                if records_by_name.get(peer, {}).get("status") != "accepted":
                    raise ChatError("Queue messages for verified contacts only.")
                _, actual = await asyncio.to_thread(api.peer_certificate, peer)
                pin(directory, peer, actual)
                mid = Outbox(directory, peer, actual).enqueue(text)
                print(f"Queued {mid[:8]} for your next verified chat with {peer}.")
                continue
            use_tui = selection.startswith("/box ")
            if use_tui:
                selection = selection.removeprefix("/box ").strip()
            if selection.isascii() and selection.isdecimal() and len(selection) <= 6:
                index = int(selection)
                if not 1 <= index <= len(records):
                    raise ChatError(
                        "Choose a contact number or type @ followed by a username."
                    )
                peer = records[index - 1]["name"]
            else:
                peer = normalize(selection.removeprefix("@"))
            record = records_by_name.get(peer)
            if record is None:
                api.call(f"contacts/{peer}", {"action": "request"})
                print(f"Sent a request to {peer}.")
                continue
            if record["status"] == "outgoing":
                print(f"Waiting for {peer} to accept your request.")
                continue
            if record["status"] == "incoming":
                api.call(f"contacts/{peer}", {"action": "accept"})

            for delay in (1, 2, 4, 0):
                try:
                    certificate, actual = await asyncio.to_thread(
                        api.peer_certificate, peer
                    )
                    try:
                        pin(directory, peer, actual)
                    except UnverifiedContact:
                        pass
                    await chat(
                        api,
                        name,
                        peer,
                        directory,
                        certificate,
                        fingerprint(certificate),
                        identity_pin=actual,
                        verify_code=True,
                        tui=use_tui,
                    )
                    break
                except RelayUnavailable:
                    if not delay:
                        raise
                    print(
                        f"Reconnecting to {peer} in {delay}s. Verify the new code before chatting.",
                        flush=True,
                    )
                    await asyncio.sleep(delay)
        except (ChatError, TimeoutError) as error:
            print(
                f"Mesh Cloud: {str(error) or 'Timed out waiting for the other person.'}"
            )
