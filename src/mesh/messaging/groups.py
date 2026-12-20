"""Only the verified owner can update a group's membership."""

import json
import time
from uuid import uuid4

from mesh.chat import ChatError
from mesh.cloud.client import normalize
from mesh.messaging.inbox import Inbox


def rosters(box: Inbox):
    result = {}
    for peer in list(box.boxes):
        for row, kind, text in box.history(peer):
            if kind != "roster":
                continue
            title, epoch, members = json.loads(text)
            room = row["sender"] + "/" + title
            if epoch > result.get(room, ("", set()))[0]:
                result[room] = (epoch, set(members))
    return result


def configure(box: Inbox, title, peers):
    title = normalize(title)
    members = {normalize(user) for user in peers} | {box.name}
    _, old = rosters(box).get(box.name + "/" + title, ("", set()))
    targets = (members | old) - {box.name}
    if not targets or len(members) > 12 or not targets <= box.boxes.keys():
        raise ChatError(
            "Choose up to 11 verified contacts. Previous members must be reachable for removal."
        )
    epoch = f"{time.time_ns():020d}-{uuid4().hex}"
    for peer in sorted(targets):
        box.queue(peer, json.dumps([title, epoch, sorted(members)]), "roster")


def send(box: Inbox, room, text):
    epoch, members = rosters(box).get(room, ("", set()))
    targets = members - {box.name}
    if box.name not in members or not targets or not targets <= box.boxes.keys():
        raise ChatError("Join the group and verify each member first.")
    if len(text.encode()) > 4096:
        raise ChatError("Group message too large.")
    for peer in sorted(targets):
        box.queue(peer, json.dumps([room, epoch, text], ensure_ascii=False), "group")


def messages(box: Inbox, room):
    epoch, members = rosters(box).get(room, ("", set()))
    if box.name not in members:
        raise ChatError("You are not a current member.")
    lines = []
    for peer in list(box.boxes):
        for row, kind, text in box.history(peer):
            if kind != "group" or row["sender"] not in members:
                continue
            target, version, body = json.loads(text)
            if (
                target == room
                and version == epoch
                and (row["sender"] != box.name or peer == min(members - {box.name}))
            ):
                lines.append((row["position"], row["sender"], body))
    for _, sender, body in sorted(lines):
        yield sender, body
