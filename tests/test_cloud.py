"""Real loopback HTTP and WebSocket tests for the optional cloud components."""

import asyncio
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import InvalidStatus

from mesh.chat import ChatError, host_context
from mesh.cloud.client import API, pin, server_url
from mesh.cloud.server import create_app
from mesh.cloud.transport import EncryptedStream, fingerprint, open_relay, peer_context


@pytest.fixture
def cloud_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[str]:
    setting = "MESH_CLOUD_MIN_PASSWORD_LENGTH"
    minimum = getattr(request, "param", None)
    if minimum is None:
        monkeypatch.delenv(setting, raising=False)
    else:
        monkeypatch.setenv(setting, minimum)
    with local_relay(tmp_path) as url:
        yield url


@contextmanager
def local_relay(tmp_path: Path) -> Iterator[str]:
    tmp_path.mkdir(exist_ok=True)
    app = create_app(f"sqlite:///{(tmp_path / 'cloud.sqlite3').as_posix()}")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="critical", ws="websockets-sansio")
        )
        worker = threading.Thread(
            target=server.run, kwargs={"sockets": [listener]}, daemon=True
        )
        worker.start()
        try:
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            worker.join(10)
            assert not worker.is_alive()


def create_account(origin: str, root: Path, name: str) -> tuple[API, str]:
    root.mkdir()
    host_context(root)
    cert = (root / "cert.pem").read_text(encoding="ascii")
    api = API(origin)
    api.call(
        "register",
        {"username": name, "password": "test-only-password", "certificate": cert},
    )
    api.login(name, "test-only-password")
    return api, cert


def test_cloud_requires_approval_and_relays_mutual_tls(
    cloud_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    relay_frames: list[bytes] = []
    original_send = ClientConnection.send

    async def capture(
        self: ClientConnection, message, text: bool | None = None
    ) -> None:
        if isinstance(message, bytes):
            relay_frames.append(message)
        await original_send(self, message, text=text)

    monkeypatch.setattr(ClientConnection, "send", capture)
    alice_home = tmp_path / "alice"
    bob_home = tmp_path / "bob"
    alice, alice_cert = create_account(cloud_url, alice_home, "alice")
    bob, bob_cert = create_account(cloud_url, bob_home, "bob")
    relay = cloud_url.replace("http:", "ws:", 1) + "/v1/relay/"
    alice.call("contacts/bob", {"action": "request"})
    assert bob.call("contacts") == [{"name": "alice", "status": "incoming"}]

    async def test_chat() -> None:
        with pytest.raises(InvalidStatus):
            async with open_relay(relay + "bob", alice.token):
                pytest.fail("An unapproved contact opened the relay")
        bob.call("contacts/alice", {"action": "accept"})
        assert alice.call("contacts/bob/certificate")["certificate"] == bob_cert

        async with asyncio.timeout(12):
            async with (
                open_relay(relay + "bob", alice.token) as left,
                open_relay(relay + "alice", bob.token) as right,
            ):
                assert await left.recv() == "mesh-relay-v1"
                assert await right.recv() == "mesh-relay-v1"
                sender = EncryptedStream(
                    left, peer_context(alice_home, bob_cert, server=True), server=True
                )
                receiver = EncryptedStream(
                    right,
                    peer_context(bob_home, alice_cert, server=False),
                    server=False,
                )
                await asyncio.gather(
                    sender.handshake(fingerprint(bob_cert)),
                    receiver.handshake(fingerprint(alice_cert)),
                )
                assert sender.verification_code() == receiver.verification_code()
                assert len(sender.verification_code()) == 8
                first = "Hello\nతెలుగు 🎉"
                second = "é" * 2048
                await asyncio.gather(sender.send(first), receiver.send(second))
                assert await sender.receive() == second
                assert await receiver.receive() == first
                assert relay_frames
                assert all(
                    first.encode() not in frame and second.encode() not in frame
                    for frame in relay_frames
                )

        bob.call("contacts/alice", {"action": "block"})
        with pytest.raises(InvalidStatus):
            async with open_relay(relay + "bob", alice.token):
                pytest.fail("A blocked contact opened the relay")
        alice.logout()
        with pytest.raises(ChatError, match="Invalid credentials"):
            alice.login("alice", "wrong password")

    asyncio.run(test_chat())


def test_cloud_pin_never_accepts_changed_identity(tmp_path: Path) -> None:
    original = "1" * 64
    replacement = "2" * 64
    with pytest.raises(ChatError, match="Verify this contact"):
        pin(tmp_path, "bob", original)
    with pytest.raises(ChatError, match="does not match"):
        pin(tmp_path, "bob", original, replacement)
    assert pin(tmp_path, "bob", original, original) == original
    with pytest.raises(ChatError, match="identity changed"):
        pin(tmp_path, "bob", replacement, replacement)


@pytest.mark.parametrize(
    "url", ["http://example.com", "https://u:p@example.com", "https://example.com/path"]
)
def test_cloud_disallows_insecure_or_credential_urls(url: str) -> None:
    with pytest.raises(ChatError):
        server_url(url)


def test_cli_registers_separate_cloud_identity(
    cloud_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import io
    import sys

    from mesh.cli import main

    monkeypatch.setenv("MESH_HOME", str(tmp_path / "client"))
    monkeypatch.setattr(
        sys, "stdin", io.StringIO("upendra\ncloud-test-password\ncloud-test-password\n")
    )
    assert main(["cloud", "--server", cloud_url, "register"]) == 0
    assert "Cloud account created" in capsys.readouterr().out
    monkeypatch.setattr(sys, "stdin", io.StringIO("upendra\n"))
    assert main(["cloud", "--server", cloud_url, "fingerprint"]) == 0
    assert len(capsys.readouterr().out.strip()) > 64
    monkeypatch.setattr(sys, "stdin", io.StringIO("upendra\ncloud-test-password\n"))
    assert main(["cloud", "--server", cloud_url, "contacts"]) == 0
    assert not (tmp_path / "client" / "accounts.sqlite3").exists()


def test_textual_chat_sends_messages_and_accepts_quit() -> None:
    from textual.widgets import Input

    from mesh.cloud.tui import ChatBox

    class Stream:
        def __init__(self) -> None:
            self.sent: list[str] = []
            self.incoming: asyncio.Queue[str] = asyncio.Queue()

        async def send(self, text: str) -> None:
            self.sent.append(text)

        async def receive(self) -> str:
            return await self.incoming.get()

    async def run() -> None:
        stream = Stream()
        app = ChatBox("chintu", stream)
        async with app.run_test() as pilot:
            app.query_one(Input).value = "hello 🌍"
            await pilot.press("enter")
            assert stream.sent == ["hello 🌍"]
            app.query_one(Input).value = "/search personal"
            await pilot.press("enter")
            assert stream.sent == ["hello 🌍"]
            app.query_one(Input).value = "/quit"
            await pilot.press("enter")

    asyncio.run(run())


@pytest.mark.parametrize(
    ("cloud_url", "allows_short_password"),
    [(None, False), ("1", True)],
    indirect=["cloud_url"],
)
def test_cloud_password_minimum(
    cloud_url: str, allows_short_password: bool, tmp_path: Path
) -> None:
    host_context(tmp_path)
    certificate = (tmp_path / "cert.pem").read_text(encoding="ascii")
    api = API(cloud_url)
    registration = {"username": "alice", "certificate": certificate}
    with pytest.raises(ChatError, match="Use a nonblank cloud password"):
        api.call("register", registration | {"password": " "})

    if not allows_short_password:
        with pytest.raises(ChatError, match="between 12 and 128"):
            api.call("register", registration | {"password": "x"})
    else:
        api.call("register", registration | {"password": "x"})
        api.login("alice", "x")


def test_one_registration_supports_online_and_nearby(
    cloud_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mesh import cli
    from mesh.cloud import cli as cloud_cli

    monkeypatch.setenv("MESH_HOME", str(tmp_path / "client"))
    monkeypatch.setenv("MESH_CLOUD_URL", cloud_url)
    monkeypatch.setattr("builtins.input", lambda _: "sai")
    monkeypatch.setattr(cli, "read_password", lambda _: "test-only-password")

    calls: list[str] = []

    async def online(api: API, name: str, *, nearby: bool) -> bool:
        assert api.token
        assert nearby
        calls.append(f"online:{name}")
        return True

    async def nearby(_accounts: object, name: str, *, offline: bool = False) -> None:
        calls.append(f"offline:{name}" if offline else f"nearby:{name}")

    monkeypatch.setattr(cloud_cli, "cloud_lobby", online)
    monkeypatch.setattr(cli, "hybrid_lobby", nearby)
    assert cli.main(["register"]) == 0
    assert cli.main(["start"]) == 0
    assert cli.main(["start", "--offline"]) == 0
    assert calls == ["online:sai", "nearby:sai", "offline:sai"]

    api = API(cloud_url)
    api.login("sai", "test-only-password")
    api.logout()


def test_start_falls_back_after_relay_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mesh import cli
    from mesh.cloud import cli as cloud_cli

    monkeypatch.setenv("MESH_HOME", str(tmp_path))
    monkeypatch.setenv("MESH_CLOUD_URL", "http://127.0.0.1:8765")
    monkeypatch.setattr("builtins.input", lambda _: "sai")
    monkeypatch.setattr(cli, "read_password", lambda _: "chosen-password")

    def unavailable(*args: object, **kwargs: object) -> None:
        raise ChatError("Could not reach the server.")

    calls: list[str] = []

    async def nearby(_accounts: object, name: str) -> None:
        calls.append(name)

    monkeypatch.setattr(cloud_cli, "connect_account", unavailable)
    monkeypatch.setattr(cli, "hybrid_lobby", nearby)
    assert cli.main(["register"]) == 0
    assert cli.main(["start"]) == 0
    assert calls == ["sai"]


def test_cloud_lobby_accepts_contact_and_uses_code_verification(
    cloud_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mesh.cloud import cli

    alice_home = tmp_path / "alice"
    alice, _ = create_account(cloud_url, alice_home, "alice")
    bob, bob_cert = create_account(cloud_url, tmp_path / "bob", "bob")
    bob.call("contacts/alice", {"action": "request"})

    monkeypatch.setattr(cli, "account_identity", lambda *_: alice_home)
    answers = iter(["1", "/box bob", "/quit"])

    async def read_selection() -> str:
        return next(answers)

    monkeypatch.setattr(cli, "terminal_line", read_selection)
    chats: list[tuple[str, str]] = []

    async def record_chat(
        api: API,
        name: str,
        peer: str,
        directory: Path,
        certificate: str,
        expected: str,
        *,
        identity_pin: str,
        verify_code: bool,
        tui: bool,
    ) -> None:
        assert identity_pin == expected
        assert verify_code
        assert tui == bool(chats)
        chats.append((peer, expected))

    monkeypatch.setattr(cli, "chat", record_chat)
    asyncio.run(cli.cloud_lobby(alice, "alice"))
    assert chats == [("bob", fingerprint(bob_cert))] * 2
    assert bob.call("contacts") == [
        {"name": "alice", "status": "accepted", "presence": "online"}
    ]
    alice.logout()
    assert bob.call("contacts")[0]["presence"] == "offline"


def test_start_recovers_when_relay_address_changes(
    cloud_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mesh import cli
    from mesh.cloud import cli as cloud_cli
    from mesh.cloud.client import RelayUnavailable, account_identity, identity

    monkeypatch.setenv("MESH_HOME", str(tmp_path))
    monkeypatch.delenv("MESH_CLOUD_URL", raising=False)
    previous = "https://old.example"
    config = tmp_path / "cloud-server"
    config.write_text(previous, encoding="utf-8")
    directory = identity(previous, "sai", create=True)
    certificate = (directory / "cert.pem").read_text(encoding="ascii")
    password = "test-only-password"
    API(cloud_url).call(
        "register",
        {"username": "sai", "password": password, "certificate": certificate},
    )
    cli.Accounts(tmp_path).register("sai", password)

    answers = iter(["sai", cloud_url])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    prompts = []

    def enter_secret(prompt):
        prompts.append(prompt)
        return password

    monkeypatch.setattr(cli, "read_password", enter_secret)
    connect = cloud_cli.connect_account

    def connect_with_outage(
        api: API, name: str, secret: str, *, can_register: bool
    ) -> None:
        if api.origin == previous:
            raise RelayUnavailable("Previous address is unavailable.")
        assert not can_register
        assert len(prompts) == 2 and cloud_url in prompts[-1]
        connect(api, name, secret, can_register=can_register)

    calls: list[str] = []

    async def lobby(api: API, name: str, *, nearby: bool) -> bool:
        assert account_identity(api, name) == directory
        calls.append(name)
        return False

    monkeypatch.setattr(cloud_cli, "connect_account", connect_with_outage)
    monkeypatch.setattr(cloud_cli, "cloud_lobby", lobby)
    assert cli.main(["start"]) == 0
    assert config.read_text(encoding="utf-8") == cloud_url
    assert calls == ["sai"]


def test_wrong_local_password_does_not_attempt_online_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mesh import cli
    from mesh.cloud import cli as cloud_cli

    monkeypatch.setenv("MESH_HOME", str(tmp_path))
    monkeypatch.setenv("MESH_CLOUD_URL", "http://127.0.0.1:8765")
    cli.Accounts(tmp_path).register("alice", "correct-password")
    monkeypatch.setattr("builtins.input", lambda _: "alice")
    monkeypatch.setattr(cli, "read_password", lambda _: "wrong-password")

    def unexpected_login(*args: object, **kwargs: object) -> None:
        pytest.fail("Incorrect local credentials reached the relay")

    monkeypatch.setattr(cloud_cli, "connect_account", unexpected_login)
    assert cli.main(["start"]) == 1


def test_active_sessions_refresh_but_expired_sessions_stay_expired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mesh.cloud import store as storage

    clock = [1000]
    monkeypatch.setattr(storage.time, "time", lambda: clock[0])
    store = storage.Store(f"sqlite:///{(tmp_path / 'sessions.sqlite3').as_posix()}")
    try:
        store.register("alice", "test-password", "certificate")
        token = store.login("alice", "test-password")
        clock[0] += storage.SESSION_SECONDS - 1
        assert store.authenticate(token) == "alice"
        clock[0] += storage.SESSION_SECONDS - 1
        assert store.authenticate(token) == "alice"
        clock[0] += storage.SESSION_SECONDS
        assert store.authenticate(token) is None
    finally:
        store.engine.dispose()


def test_default_relay_and_explicit_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mesh.cloud.cli import configured_api

    monkeypatch.setenv("MESH_HOME", str(tmp_path))
    monkeypatch.delenv("MESH_CLOUD_URL", raising=False)
    assert configured_api().origin == "https://mesh-relay-8eem.onrender.com"
    (tmp_path / "cloud-server").write_text("http://127.0.0.1:8765")
    assert configured_api().origin == "http://127.0.0.1:8765"


def test_revoke_other_sessions(cloud_url: str, tmp_path: Path) -> None:
    first, _ = create_account(cloud_url, tmp_path / "alice", "alice")
    second = API(cloud_url)
    second.login("alice", "test-only-password")
    second.call("logout-others", {})
    with pytest.raises(ChatError):
        first.call("contacts")
    assert second.call("contacts") == []


def test_doctor_checks_relay_without_registration(cloud_url, monkeypatch, capsys):
    from mesh.cli import main

    monkeypatch.setenv("MESH_CLOUD_URL", cloud_url)
    assert main(["doctor"]) == 0
    assert "Relay ready." in capsys.readouterr().out


def test_short_local_password_can_upgrade_at_first_sign_in(
    cloud_url, tmp_path, monkeypatch
):
    from mesh import cli
    from mesh.cloud import cli as cloud_cli

    monkeypatch.setenv("MESH_HOME", str(tmp_path))
    monkeypatch.setenv("MESH_CLOUD_URL", cloud_url)
    monkeypatch.setattr("builtins.input", lambda _: "sai")
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    passwords = iter(["x", "x", "x", "new-test-password", "new-test-password"])
    monkeypatch.setattr(cli, "read_password", lambda _: next(passwords))

    async def lobby(api, name, *, nearby):
        assert api.token and nearby
        return False

    monkeypatch.setattr(cloud_cli, "cloud_lobby", lobby)
    assert cli.main(["register"]) == 0
    assert cli.main(["start"]) == 0
    assert cli.Accounts(tmp_path).authenticate("sai", "new-test-password") == "sai"
    api = API(cloud_url)
    api.login("sai", "new-test-password")
    api.logout()


def test_backup_restore_across_devices(cloud_url, tmp_path, monkeypatch):
    from mesh import cli
    from mesh.cloud import cli as cloud_cli
    from mesh.cloud.client import identity_path
    from mesh.cloud.recovery import restore

    first, second = tmp_path / "first", tmp_path / "second"
    monkeypatch.setenv("MESH_CLOUD_URL", cloud_url)
    monkeypatch.setenv("MESH_HOME", str(first))
    password = "account-password"
    secret = "separate-backup-passphrase"
    api = API(cloud_url)
    cloud_cli.register_on_relay(api, "alice", password)
    key = (identity_path(cloud_url, "alice") / "key.pem").read_bytes()
    path = tmp_path / "backup.mesh"
    monkeypatch.setattr("builtins.input", lambda _: "alice")
    prompts = iter([password, secret, secret, password, secret])
    monkeypatch.setattr(cloud_cli, "read_password", lambda _: next(prompts))
    assert cli.main(["cloud", "backup", str(path)]) == 0
    data = path.read_bytes()
    assert key not in data and password.encode() not in data

    monkeypatch.setenv("MESH_HOME", str(second))
    api.login("alice", password)
    target = identity_path(cloud_url, "alice")
    with pytest.raises(ChatError):
        restore(api, "alice", path, "wrong passphrase")
    with pytest.raises(ChatError):
        restore(api, "bob", path, secret)
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    with pytest.raises(ChatError):
        restore(api, "alice", path, secret)
    assert not target.exists()
    path.write_bytes(data)
    assert cli.main(["cloud", "restore", str(path)]) == 0
    assert (target / "key.pem").read_bytes() == key
    with pytest.raises(ChatError, match="already exists"):
        restore(api, "alice", path, secret)
    api.logout()


def test_reserved_messages_survive_real_relay(cloud_url, tmp_path, monkeypatch, capsys):
    from mesh.cloud import client

    alice, ac = create_account(cloud_url, tmp_path / "alice", "alice")
    bob, bc = create_account(cloud_url, tmp_path / "bob", "bob")
    alice.call("contacts/bob", {"action": "request"})
    bob.call("contacts/alice", {"action": "accept"})
    messages = [
        "mesh-transfer-v1:hello",
        'mesh-transfer-v1:["name",3]',
        'mesh-attachment-v1:["file","YQ=="]',
        "mesh-transfer-v1:".ljust(4096, "x"),
        "still chatting",
    ]

    async def exchange():
        inputs: asyncio.Queue[str] = asyncio.Queue()
        for message in messages:
            inputs.put_nowait(message)
        monkeypatch.setattr(client, "terminal_line", inputs.get)
        original = client.visible
        received = []

        def observe(text):
            received.append(text)
            if len(received) == len(messages):
                inputs.put_nowait("/quit")
            return original(text)

        monkeypatch.setattr(client, "visible", observe)
        async with asyncio.timeout(15):
            await asyncio.gather(
                client.chat(
                    alice, "alice", "bob", tmp_path / "alice", bc, fingerprint(bc)
                ),
                client.chat(bob, "bob", "alice", tmp_path / "bob", ac, fingerprint(ac)),
            )
        assert received == messages

    asyncio.run(exchange())
    assert "still chatting" in capsys.readouterr().out


def test_renewal_keeps_pin_and_rejects_substitution(cloud_url, tmp_path, monkeypatch):
    from mesh.cloud.client import account_identity, identity_path
    from mesh.cloud.renewal import certificate

    monkeypatch.setenv("MESH_HOME", str(tmp_path))
    home = identity_path(cloud_url, "alice")
    home.mkdir(parents=True)
    host_context(home, valid_days=1)
    original = (home / "cert.pem").read_text()
    alice = API(cloud_url)
    password = "fixture-password"
    alice.call(
        "register", {"username": "alice", "password": password, "certificate": original}
    )
    alice.login("alice", password)
    bob, other = create_account(cloud_url, tmp_path / "bob", "bob")
    alice.call("contacts/bob", {"action": "request"})
    bob.call("contacts/alice", {"action": "accept"})
    with pytest.raises(ChatError, match="Invalid certificate renewal"):
        alice.call("renew", {"certificate": other})
    assert account_identity(alice, "alice") == home
    current, anchor = bob.peer_certificate("alice")
    assert anchor == fingerprint(original)
    assert (
        certificate(current).not_valid_after_utc
        > certificate(original).not_valid_after_utc
    )
    assert current == alice.renewed
    alice.logout()
    alice.login("alice", password)
    account_identity(alice, "alice")
    assert alice.renewed == current
    assert (home / "cert.pem").read_text() == original

    async def exchange():
        relay = cloud_url.replace("http:", "ws:") + "/v1/relay/"
        async with (
            asyncio.timeout(15),
            open_relay(relay + "bob", alice.token) as left,
            open_relay(relay + "alice", bob.token) as right,
        ):
            assert await left.recv() == await right.recv() == "mesh-relay-v1"
            a = EncryptedStream(
                left,
                peer_context(home, other, server=True, local_pem=current),
                server=True,
            )
            b = EncryptedStream(
                right,
                peer_context(tmp_path / "bob", current, server=False),
                server=False,
            )
            await asyncio.gather(
                a.handshake(fingerprint(other)), b.handshake(fingerprint(current))
            )
            await a.send("renewed")
            assert await b.receive() == "renewed"

    asyncio.run(exchange())


def test_passive_requests_and_absolute_session_limit(tmp_path, monkeypatch):
    from mesh.cloud import store

    clock = [1000]
    monkeypatch.setattr(store.time, "time", lambda: clock[0])
    db = store.Store(f"sqlite:///{(tmp_path / 'auth.db').as_posix()}")
    try:
        db.register("user", "example password", "certificate")
        token = db.login("user", "example password")
        clock[0] += store.SESSION_SECONDS - 1
        assert db.authenticate(token, active=False) == "user"
        clock[0] += 1
        assert db.authenticate(token, active=False) is None
        token = db.login("user", "example password")
        start = clock[0]
        for elapsed in range(0, store.MAX_SESSION_SECONDS, 600):
            clock[0] = start + elapsed
            assert db.authenticate(token) == "user"
        clock[0] = start + store.MAX_SESSION_SECONDS
        assert db.authenticate(token) is None
    finally:
        db.engine.dispose()


def test_transfer_reuses_checks_and_block_takes_effect(
    cloud_url, tmp_path, monkeypatch
):
    from websockets.exceptions import ConnectionClosed

    from mesh.cloud.store import Store

    alice, _ = create_account(cloud_url, tmp_path / "alice", "alice")
    bob, _ = create_account(cloud_url, tmp_path / "bob", "bob")
    alice.call("contacts/bob", {"action": "request"})
    bob.call("contacts/alice", {"action": "accept"})
    checked = []
    allowed = Store.allowed

    def count(db, user, peer):
        checked.append(user)
        return allowed(db, user, peer)

    monkeypatch.setattr(Store, "allowed", count)

    async def run():
        relay = cloud_url.replace("http:", "ws:") + "/v1/relay/"
        async with (
            asyncio.timeout(15),
            open_relay(relay + "bob", alice.token) as left,
            open_relay(relay + "alice", bob.token) as right,
        ):
            assert await left.recv() == await right.recv() == "mesh-relay-v1"
            for i in range(80):
                data = bytes([i]) * 4096
                await left.send(data)
                assert await right.recv() == data
            assert len(checked) < 40
            bob.call("contacts/alice", {"action": "block"})
            await left.send(b"blocked")
            with pytest.raises(ConnectionClosed):
                await right.recv()

    asyncio.run(run())


def test_initial_contact_retry_and_chat_reverification(
    cloud_url, tmp_path, monkeypatch
):
    from mesh.cloud import cli
    from mesh.cloud.client import RelayUnavailable

    alice, _ = create_account(cloud_url, tmp_path / "alice", "alice")
    bob, _ = create_account(cloud_url, tmp_path / "bob", "bob")
    alice.call("contacts/bob", {"action": "request"})
    bob.call("contacts/alice", {"action": "accept"})
    original = alice.call
    attempts = []

    def flaky(path, payload=None):
        attempts.append(path)
        if len(attempts) == 1:
            raise RelayUnavailable("test outage")
        return original(path, payload)

    monkeypatch.setattr(alice, "call", flaky)
    answers = iter(["bob", "/quit"])

    async def read():
        return next(answers)

    chats = []

    async def chat(*args, **kwargs):
        chats.append(kwargs["verify_code"])
        if len(chats) == 1:
            raise RelayUnavailable("test disconnect")

    monkeypatch.setattr(cli, "chat", chat)
    monkeypatch.setattr(cli, "terminal_line", read)
    monkeypatch.setattr(cli, "account_identity", lambda *_: tmp_path / "alice")
    asyncio.run(cli.cloud_lobby(alice, "alice"))
    assert attempts[:2] == ["contacts", "contacts"]
    assert chats == [True, True]


@pytest.mark.parametrize("command,size", [("/send", 64), ("/file", 9182)])
def test_chatbox_file_commands(tmp_path, command, size):
    from textual.widgets import Input

    from mesh.cloud.tui import ChatBox

    class Echo:
        def __init__(self):
            self.frames = asyncio.Queue()

        async def send(self, text):
            await self.frames.put(text)

        async def receive(self):
            return await self.frames.get()

    async def run():
        source = tmp_path / "sample data.bin"
        target = tmp_path / "saved.bin"
        payload = b"x" * size
        source.write_bytes(payload)
        app = ChatBox("friend", Echo())
        async with app.run_test() as pilot:
            field = app.query_one(Input)
            field.value = f"{command} {source}"
            await pilot.press("enter")
            async with asyncio.timeout(5):
                while not app.files.pending.exists():
                    await pilot.pause(0.02)
            field.value = f"/save {source}"
            await pilot.press("enter")
            assert app.files.pending.exists()
            field.value = f"/save {target}"
            await pilot.press("enter")
            assert target.read_bytes() == payload
            assert not app.files.pending.exists()

    asyncio.run(run())


def test_legacy_session_migration_preserves_accounts(tmp_path):
    import sqlite3
    from contextlib import closing

    from mesh.cloud.store import Store

    path = tmp_path / "legacy.sqlite"
    url = f"sqlite:///{path.as_posix()}"
    db = Store(url)
    db.register("alice", "fixture-password", "unchanged")
    db.engine.dispose()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TABLE sessions")
        conn.execute(
            "CREATE TABLE sessions(digest TEXT PRIMARY KEY,name TEXT,expires INTEGER)"
        )
        conn.execute("INSERT INTO sessions VALUES ('old','alice',2147483647)")
    upgraded = Store(url)
    try:
        with closing(sqlite3.connect(path)) as conn:
            assert conn.execute("SELECT count(*) FROM sessions").fetchone() == (0,)
        token = upgraded.login("alice", "fixture-password")
        assert upgraded.authenticate(token) == "alice"
        assert upgraded.certificate("alice") == "unchanged"
    finally:
        upgraded.engine.dispose()


def test_three_member_private_room(cloud_url, tmp_path):
    from contextlib import AsyncExitStack
    from itertools import combinations

    from mesh.cloud.delivery import Outbox
    from mesh.cloud.rooms import connect_member, room_command

    users = ("alice", "bob", "cara")
    accounts = {u: create_account(cloud_url, tmp_path / u, u) for u in users}
    for a, b in combinations(users, 2):
        accounts[a][0].call("contacts/" + b, {"action": "request"})
        accounts[b][0].call("contacts/" + a, {"action": "accept"})
        for me, peer in ((a, b), (b, a)):
            value = fingerprint(accounts[peer][1])
            pin(tmp_path / me, peer, value, value)

    async def run():
        await room_command(
            accounts["alice"][0], tmp_path / "alice", "alice", "/invite study bob cara"
        )
        assert (
            "/room study alice bob cara"
            in Outbox(
                tmp_path / "alice", "bob", fingerprint(accounts["bob"][1])
            ).pending()[0][1]
        )
        async with AsyncExitStack() as stack, asyncio.timeout(25):
            pairs = [(a, b) for a in users for b in users if a != b]
            streams = await asyncio.gather(
                *(
                    connect_member(stack, accounts[a][0], tmp_path / a, a, b, "f" * 64)
                    for a, b in pairs
                )
            )
            links = dict(zip(pairs, streams, strict=True))
            await asyncio.gather(*(links[a, b].send("hello " + a) for a, b in pairs))
            for a, b in pairs:
                assert await links[b, a].receive() == "hello " + a

    asyncio.run(run())


def test_revoke_only_owned_device(cloud_url, tmp_path):
    first, _ = create_account(cloud_url, tmp_path / "alice", "alice")
    other, _ = create_account(cloud_url, tmp_path / "bob", "bob")
    second = API(cloud_url)
    second.login("alice", "test-only-password")
    rows = first.call("devices")
    assert len(rows) == 2
    assert first.token not in str(rows) and second.token not in str(rows)
    key = next(row["id"] for row in rows if not row["current"])
    with pytest.raises(ChatError):
        other.call(f"devices/{key}/revoke", {})
    assert second.call("contacts") == []
    first.call(f"devices/{key}/revoke", {})
    with pytest.raises(ChatError):
        second.call("contacts")
    assert len(first.call("devices")) == 1


def test_chatbox_shortcuts_preserve_draft():
    from unittest.mock import AsyncMock

    from textual.widgets import Input

    from mesh.cloud.tui import ChatBox

    async def run():
        stream = AsyncMock()
        messages: asyncio.Queue[str] = asyncio.Queue()
        stream.receive = messages.get
        box = ChatBox("alice", stream)
        async with box.run_test() as pilot:
            field = box.query_one(Input)
            field.value = "draft"
            await pilot.press("f3")
            assert field.value == "draft"
            field.value = ""
            original = box.theme
            alerts = box.alerts
            await pilot.press("f2", "f3", "f4")
            assert field.value == "/search "
            assert box.theme != original
            assert box.alerts != alerts
            await pilot.press("ctrl+q")

    asyncio.run(run())


def test_relay_selection_checks_only_configured_origins(cloud_url, monkeypatch):
    from mesh.cloud.routes import backups, choose_backup

    primary = "https://example.org"
    monkeypatch.setenv("MESH_BACKUP_RELAYS", f"{primary},{cloud_url},{cloud_url}")
    assert backups(primary) == [cloud_url]
    assert choose_backup(primary) == cloud_url
    monkeypatch.setenv("MESH_BACKUP_RELAYS", "http://example.org")
    with pytest.raises(ChatError):
        backups(primary)


@pytest.mark.parametrize("route", ["", "campus"])
def test_two_relay_verified_exchange(tmp_path, monkeypatch, route):
    import json
    from contextvars import ContextVar

    from mesh.cloud import client

    monkeypatch.setenv("MESH_FEDERATION_KEY", "a" * 48)
    monkeypatch.delenv("MESH_FEDERATION_HUB", raising=False)
    if route:
        monkeypatch.setenv(
            "MESH_FEDERATION_ROUTES", json.dumps({route: {"key": "b" * 48}})
        )
    with local_relay(tmp_path / "left") as left:
        if route:
            monkeypatch.setenv(
                "MESH_FEDERATION_ROUTES",
                json.dumps({route: {"key": "b" * 48, "hub": left}}),
            )
        monkeypatch.setenv("MESH_FEDERATION_HUB", left)
        with local_relay(tmp_path / "right") as right:
            alice, _ = create_account(left, tmp_path / "alice", "alice")
            bob, _ = create_account(right, tmp_path / "bob", "bob")

            async def exchange():
                with pytest.raises(InvalidStatus):
                    async with open_relay(
                        left.replace("http", "ws") + "/v1/cross/alice?from=bob", "wrong"
                    ):
                        pytest.fail("Invalid partner authenticated")
                codes = []
                code = EncryptedStream.verification_code
                both = asyncio.Event()
                received = set()
                complete = asyncio.Event()

                def capture(stream):
                    codes.append(code(stream))
                    if len(codes) == 2:
                        both.set()
                    return codes[-1]

                def observe(text):
                    received.add((participant.get(), text))
                    if {("bob", "hello"), ("alice", "హలో")} <= received:
                        complete.set()
                    return text

                participant: ContextVar[str] = ContextVar("participant")
                answers = {"alice": iter(["y", "hello"]), "bob": iter(["y", "హలో"])}

                async def prompts():
                    await both.wait()
                    assert len(codes) == 2 and codes[0] == codes[1]
                    answer = next(answers[participant.get()], None)
                    if answer:
                        return answer
                    await complete.wait()
                    return "/quit"

                monkeypatch.setattr(EncryptedStream, "verification_code", capture)
                monkeypatch.setattr(client, "visible", observe)
                monkeypatch.setattr(client, "terminal_line", prompts)

                async def run_client(api, name, peer):
                    participant.set(name)
                    await client.chat(
                        api,
                        name,
                        peer,
                        tmp_path / name,
                        "",
                        "",
                        federated=True,
                        route=route,
                    )

                async with asyncio.timeout(20):
                    await asyncio.gather(
                        run_client(alice, "alice", "bob"),
                        run_client(bob, "bob", "alice"),
                    )
                assert complete.is_set()

            asyncio.run(exchange())


def test_concurrent_relay_load(cloud_url, tmp_path):
    """Run independent, verified streams and check every numbered message."""
    import os
    import time
    import tracemalloc

    pairs = int(os.getenv("MESH_LOAD_PAIRS", "2"))
    rounds = int(os.getenv("MESH_LOAD_ROUNDS", "5"))
    assert 1 <= pairs <= 6 and 1 <= rounds <= 1000
    users = [f"client{i}" for i in range(pairs * 2)]
    accounts = {
        user: create_account(cloud_url, tmp_path / user, user) for user in users
    }
    matches = list(zip(users[::2], users[1::2], strict=True))
    for a, b in matches:
        accounts[a][0].call("contacts/" + b, {"action": "request"})
        accounts[b][0].call("contacts/" + a, {"action": "accept"})

    async def run():
        barrier = asyncio.Barrier(pairs)

        async def conversation(a, b):
            first, ac = accounts[a]
            second, bc = accounts[b]
            url = cloud_url.replace("http", "ws") + "/v1/relay/"
            async with (
                open_relay(url + b, first.token) as left,
                open_relay(url + a, second.token) as right,
            ):
                assert await left.recv() == await right.recv() == "mesh-relay-v1"
                sender = EncryptedStream(
                    left, peer_context(tmp_path / a, bc, server=True), server=True
                )
                receiver = EncryptedStream(
                    right, peer_context(tmp_path / b, ac, server=False), server=False
                )
                await asyncio.gather(
                    sender.handshake(fingerprint(bc)),
                    receiver.handshake(fingerprint(ac)),
                )
                assert sender.verification_code() == receiver.verification_code()
                await barrier.wait()
                for index in range(rounds):
                    one = f"{a}-{index} హలో 🌎"
                    two = f"{b}-{index}".ljust(4096, "x")
                    await asyncio.gather(sender.send(one), receiver.send(two))
                    assert await sender.receive() == two
                    assert await receiver.receive() == one

        async with asyncio.timeout(120):
            await asyncio.gather(*(conversation(a, b) for a, b in matches))

    tracemalloc.start()
    try:
        start = time.perf_counter()
        asyncio.run(run())
        elapsed = time.perf_counter() - start
        peak = tracemalloc.get_traced_memory()[1]
        print(
            f"{2 * pairs * rounds} texts in {elapsed:.2f}s including handshakes, peak Python allocations {peak} bytes"
        )
    finally:
        tracemalloc.stop()
