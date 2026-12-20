"""Send, receive and acknowledge encrypted records across linked devices."""

import hmac
import json
import re
from uuid import uuid4

from nacl.public import Box

from mesh.chat import ChatError
from mesh.cloud.client import API, normalize, pin
from mesh.cloud.transport import fingerprint
from mesh.security.mail import code, keys, seal, unseal, verify
from mesh.storage.journal import Journal


class Inbox:
    def __init__(self, api: API, name: str, home):
        self.api, self.name, self.home = api, name, home
        self.key, bundle = keys(home, name)
        self.journal = Journal(home)
        self.boxes: dict[str, Box] = {}
        self.signals: list[tuple[str, str]] = []
        api.call("mail", bundle)

    def verify(self, peer, confirmation=""):
        peer = normalize(peer)
        _, actual = self.api.peer_certificate(peer)
        expected = code(fingerprint(self.api.certificate), actual)
        if confirmation:
            if not hmac.compare_digest(expected.encode(), confirmation.encode()):
                raise ChatError("Codes differ. Connection refused.")
            pin(self.home, peer, actual, actual)
        return expected

    def queue(self, peer, text, kind="text"):
        if peer not in self.boxes:
            raise ChatError("Select a verified contact first.")
        mid = uuid4().hex
        item = {
            "sender": self.name,
            "recipient": peer,
            "mid": mid,
            "body": seal(self.boxes[peer], self.name, peer, mid, kind, text),
        }
        self.journal.append(peer, item, "pending")
        return item

    def receive(self, peer, item):
        if {item["sender"], item["recipient"]} != {self.name, peer}:
            raise ChatError("Wrong conversation")
        kind, text = unseal(self.boxes[peer], item)
        validate(kind, text, item["sender"])
        incoming = item["sender"] == peer
        receipt = text if incoming and kind == "receipt" else ""
        visible = kind not in ("receipt", "ice")
        added = self.journal.append(peer, item, "stored", incoming and visible, receipt)
        if incoming and added:
            if visible:
                self.queue(peer, item["mid"], "receipt")
            elif kind == "ice":
                self.signals.append((peer, text))

    def sync(self, peer):
        peer = normalize(peer)
        if peer not in self.boxes:
            pem, actual = self.api.peer_certificate(peer)
            pin(self.home, peer, actual)
            bundle = self.api.call(f"mail/{peer}")["key"]
            if not bundle:
                raise ChatError(f"{peer} needs to open the inbox once.")
            self.boxes[peer] = Box(self.key, verify(peer, pem, bundle))
        for _ in range(4):
            page = self.api.call(f"mail/{peer}?after={self.journal.cursor(peer)}")[
                "items"
            ]
            for item in page:
                try:
                    self.receive(peer, item)
                except ChatError:
                    self.journal.advance(peer, item["seq"])
                    raise
                self.journal.advance(peer, item["seq"])
            if len(page) < 12:
                break
        for item in self.journal.rows(peer, True)[:64]:
            self.api.call(f"mail/{peer}", {"mid": item["mid"], "body": item["body"]})
            self.journal.stored(item)

    def history(self, peer):
        for row in self.journal.rows(peer):
            kind, text = unseal(self.boxes[peer], row)
            if kind not in ("receipt", "ice"):
                yield row, kind, text


def validate(kind, text, sender):
    if kind in ("text", "ice"):
        return
    try:
        if kind == "receipt" and re.fullmatch("[a-f0-9]{32}", text):
            return
        fields = json.loads(text)
        if not isinstance(fields, list):
            raise TypeError
        if kind == "media":
            key, i, n, part = fields
            if (
                re.fullmatch("[0-9a-f]{32}", key)
                and type(i) is int
                and type(n) is int
                and 0 <= i < n <= 64
                and isinstance(part, str)
                and len(part) <= 4000
            ):
                return
        elif (
            kind == "group"
            and len(fields) == 3
            and all(isinstance(value, str) for value in fields)
        ):
            return
        elif kind == "roster":
            title, epoch, users = fields
            if (
                isinstance(title, str)
                and title == normalize(title)
                and isinstance(epoch, str)
                and isinstance(users, list)
                and sender in users
                and len(users) <= 12
                and all(
                    isinstance(user, str) and user == normalize(user) for user in users
                )
            ):
                return
    except (TypeError, ValueError, RecursionError) as exc:
        raise ChatError("Malformed inbox event.") from exc
    raise ChatError("Unsupported inbox event.")
