"""Cloud subcommands loaded only when the optional client is installed."""

import asyncio
import os
from argparse import Namespace
from contextlib import contextmanager, suppress

from mesh.chat import ChatError
from mesh.cli import read_password
from mesh.cloud.client import API, chat, identity, normalize, pin, server_url, visible
from mesh.cloud.transport import fingerprint
from mesh.config import config_dir


@contextmanager
def signed_in(api: API, name: str, password: str):
    api.login(name, password)
    try:
        yield
    finally:
        with suppress(ChatError, OSError):
            api.logout()


def run_cloud(args: Namespace) -> None:
    config = config_dir() / "cloud-server"
    if args.action == "config":
        origin = server_url(args.origin)
        config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        config.write_text(origin, encoding="utf-8")
        print(f"Mesh Cloud server: {origin}")
        return

    origin = args.server or os.getenv("MESH_CLOUD_URL")
    if not origin and config.is_file():
        origin = config.read_text(encoding="utf-8").strip()
    if not origin:
        raise ChatError(
            "Configure a relay with mesh cloud config https://your-server first."
        )
    api = API(origin)
    name = normalize(input("Cloud username: "))
    if args.action == "fingerprint":
        directory = identity(api.origin, name)
        print(fingerprint((directory / "cert.pem").read_text(encoding="ascii")))
        return
    password = read_password("Cloud password: ")
    if args.action == "register":
        if not password.strip() or len(password) > 128:
            raise ChatError("Use a nonblank cloud password of up to 128 characters.")
        if password != read_password("Confirm password: "):
            raise ChatError("Passwords do not match.")
        directory = identity(api.origin, name, create=True)
        certificate = (directory / "cert.pem").read_text(encoding="ascii")
        api.call(
            "register",
            {"username": name, "password": password, "certificate": certificate},
        )
        print("Cloud account created. Your LAN account remains separate.")
        return

    with signed_in(api, name, password):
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

        directory = identity(api.origin, name)
        certificate = api.call(f"contacts/{peer}/certificate")["certificate"]
        actual = fingerprint(certificate)
        if args.action == "verify":
            pin(directory, peer, actual, args.fingerprint)
            print(f"Saved verified identity for {peer}.")
        else:
            expected = pin(directory, peer, actual)
            asyncio.run(
                chat(api, name, peer, directory, certificate, expected, tui=args.tui)
            )
