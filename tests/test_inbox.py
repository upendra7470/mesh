import asyncio
import json

import pytest
from test_cloud import create_account, local_relay

from mesh.chat import ChatError
from mesh.messaging import groups, media
from mesh.messaging.inbox import Inbox
from mesh.network.direct import Direct
from mesh.security.mail import keys, verify


@pytest.fixture
def pair(tmp_path):
    with local_relay(tmp_path) as origin:
        alice, _ = create_account(origin, tmp_path / "alice", "alice")
        bob, _ = create_account(origin, tmp_path / "bob", "bob")
        a = Inbox(alice, "alice", tmp_path / "alice")
        b = Inbox(bob, "bob", tmp_path / "bob")
        with pytest.raises(ChatError):
            a.sync("bob")
        alice.call("contacts/bob", {"action": "request"})
        bob.call("contacts/alice", {"action": "accept"})
        number = a.verify("bob")
        assert number == b.verify("alice")
        with pytest.raises(ChatError):
            a.verify("bob", "wrong")
        with pytest.raises(ChatError):
            a.sync("bob")
        a.verify("bob", number)
        b.verify("alice", number)
        a.sync("bob")
        b.sync("alice")
        yield a, b


def test_offline_delivery(pair):
    a, b = pair
    b.api.logout()
    text = "నమస్కారం 🌏\n" + ("a" * 4000)
    message = a.queue("bob", text)
    assert text not in message["body"]
    a = Inbox(a.api, a.name, a.home)
    a.sync("bob")
    a.api.logout()
    b.api.login("bob", "test-only-password")
    b.sync("alice")
    b.sync("alice")
    assert b.journal.unread("alice") == 1
    assert [t for _, _, t in b.history("alice")] == [text]
    a.api.login("alice", "test-only-password")
    a.sync("bob")
    assert next(a.history("bob"))[0]["state"] == "delivered"
    with pytest.raises(ChatError):
        b.receive("alice", dict(message, mid="0" * 32))
    with pytest.raises(ChatError):
        verify("bob", a.api.certificate, keys(b.home, "bob")[1])
    a.api.call("contacts/bob", {"action": "block"})
    with pytest.raises(ChatError):
        b.sync("alice")


def test_group_and_media(pair):
    a, b = pair
    groups.configure(a, "lab", ["bob"])
    a.sync("bob")
    b.sync("alice")
    groups.send(b, "alice/lab", "hi")
    b.sync("alice")
    a.sync("bob")
    assert list(groups.messages(a, "alice/lab")) == [("bob", "hi")]
    groups.configure(a, "lab", [])
    a.sync("bob")
    b.sync("alice")
    with pytest.raises(ChatError):
        groups.send(b, "alice/lab", "unauthorized")
    data = b"a" * 5500
    for chunk in media.chunks(data):
        a.queue("bob", chunk, "media")
    a.sync("bob")
    b.sync("alice")
    assert media.latest(b, "alice") == data


def test_direct(pair, monkeypatch):
    # Keep the test on real loopback sockets regardless of network interfaces.
    monkeypatch.setattr("aioice.ice.get_host_addresses", lambda **kwargs: ["127.0.0.1"])

    async def run():
        a, b = pair
        left, right = Direct(a), Direct(b)
        try:
            async with asyncio.timeout(15):
                await left.negotiate("bob")
                a.sync("bob")
                b.sync("alice")
                await right.negotiate(*b.signals.pop())
                b.sync("alice")
                a.sync("bob")
                await left.negotiate(*a.signals.pop())
                while not left.ready("bob"):
                    await asyncio.sleep(0.05)
                left.send(a.queue("bob", "direct"))
                peer, raw = await right.events.get()
                mid, body = json.loads(raw)
                b.receive(
                    peer, {"sender": peer, "recipient": "bob", "mid": mid, "body": body}
                )
                assert next(b.history("alice"))[2] == "direct"
                a.sync("bob")
                b.sync("alice")
                assert len(list(b.history("alice"))) == 1
        finally:
            await left.close()
            await right.close()

    asyncio.run(run())


def test_terminal(pair):
    from textual.widgets import Input

    from mesh.ui.inbox import MailApp

    async def run():
        a, b = pair
        app = MailApp(a)
        async with app.run_test() as pilot:
            async with asyncio.timeout(10):
                while app.peer != "bob":
                    await pilot.pause(0.1)
            app.query_one(Input).focus()
            await pilot.press("h", "i", "enter")
            async with asyncio.timeout(10):
                while a.journal.rows("bob", True):
                    await pilot.pause(0.1)
            b.sync("alice")
            assert next(b.history("alice"))[2] == "hi"

    asyncio.run(run())


def test_link_and_replay(tmp_path, monkeypatch):
    from mesh.cloud.cli import register_on_relay
    from mesh.cloud.client import API, account_identity
    from mesh.core import session
    from mesh.security.link import accept, export

    with local_relay(tmp_path) as origin:
        monkeypatch.setenv("MESH_HOME", str(tmp_path / "one"))
        api = API(origin)
        secret = "long transfer passphrase"
        register_on_relay(api, "alice", "account-password")
        api.login("alice", "account-password")
        assert api.call("session")["name"] == "alice"
        payload = export(api, "alice", secret)
        assert secret not in payload
        first = Inbox(api, "alice", account_identity(api, "alice"))
        bob, _ = create_account(origin, tmp_path / "bob", "bob")
        other = Inbox(bob, "bob", tmp_path / "bob")
        api.call("contacts/bob", {"action": "request"})
        bob.call("contacts/alice", {"action": "accept"})
        code = first.verify("bob")
        first.verify("bob", code)
        other.verify("alice", code)
        first.sync("bob")
        first.queue("bob", "before linking")
        first.sync("bob")
        monkeypatch.setenv("MESH_HOME", str(tmp_path / "two"))
        with pytest.raises(ChatError):
            accept(api, "alice", "wrong", payload)
        accept(api, "alice", secret, payload)
        second = Inbox(api, "alice", account_identity(api, "alice"))
        with pytest.raises(ChatError):
            second.sync("bob")
        second.verify("bob", code)
        second.sync("bob")
        assert next(second.history("bob"))[2] == "before linking"
        saved = api.token
        api.logout()
        actions = []

        def vault(api, action):
            actions.append(action)
            return saved

        monkeypatch.setattr(session, "vault", vault)
        assert not session.resume(api)
        assert actions == ["load", "forget"]


def test_bad_mail_does_not_stall(pair):
    a, b = pair
    a.api.call("mail/bob", {"mid": "a" * 32, "body": "a" * 80})
    item = a.queue("bob", "next")
    a.api.call("mail/bob", {"mid": item["mid"], "body": item["body"]})
    with pytest.raises(ChatError):
        b.sync("alice")
    b.sync("alice")
    assert next(b.history("alice"))[2] == "next"
