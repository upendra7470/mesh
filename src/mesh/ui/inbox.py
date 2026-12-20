"""Keyboard inbox. Poll contacts without blocking the terminal."""

import asyncio
import json
import os
import time
import wave
from pathlib import Path
from typing import ClassVar

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.widgets import Footer, Header, Input, OptionList, RichLog, Static

from mesh.chat import ChatError
from mesh.cloud.client import RelayResponseError, UnverifiedContact, normalize
from mesh.cloud.conversation import visible
from mesh.messaging import groups, media
from mesh.messaging.inbox import Inbox
from mesh.network.direct import Direct

HELP = """↑ ↓ choose · Enter open · Tab switch · Ctrl+Q quit
/add NAME   /accept NAME   /block NAME   /verify CODE   /search WORD
/group TITLE NAME NAME ... replaces your roster · /groups · /open OWNER/TITLE
/record SECONDS · /media PATH · /preview · /save NEW_PATH · /logout"""


class MailApp(App):
    CSS = """
    OptionList {width: 28; border-right: solid $accent;}
    RichLog {width: 1fr; padding: 0 1;}
    Static {height: auto; max-height: 6; color: $accent; padding: 0 1;}
    """
    BINDINGS: ClassVar = [
        ("ctrl+q", "quit", "Quit"),
        ("f1", "help", "Help"),
        ("escape", "contacts", "Contacts"),
    ]

    def __init__(self, box: Inbox):
        super().__init__()
        self.box = box
        self.title = f"Mesh · {box.name}"
        self.peer = ""
        self.room = ""
        self.people: list[dict] = []
        self.labels: list[str] = []
        self.hints: dict[str, str] = {}
        self.last_lines = []
        self.busy = False
        self.logout = False
        self.activity = self.last_touch = 0.0
        self.last_success = time.monotonic()
        self.direct = (
            Direct(box, os.getenv("MESH_STUN", ""))
            if os.getenv("MESH_DIRECT") == "1"
            else None
        )

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            yield OptionList()
            yield RichLog(wrap=True, markup=False)
        yield Static("Connecting…", markup=False)
        yield Input(placeholder="Message or /help")
        yield Footer()

    def notice(self, text):
        self.query_one(Static).update(Text(text))

    def action_help(self):
        self.notice(HELP)

    def action_contacts(self):
        self.query_one(OptionList).focus()

    def on_mount(self):
        self.set_interval(3, self.schedule_poll)
        if self.direct:
            self.set_interval(0.2, self.drain)
        self.schedule_poll()
        self.query_one(Input).focus()

    async def on_unmount(self):
        if self.direct:
            await self.direct.close()

    def schedule_poll(self):
        if not self.busy:
            self.run_worker(self.poll())

    def sync(self):
        if self.activity > self.last_touch and time.monotonic() - self.last_touch > 30:
            self.box.api.call("session/activity", {})
            self.last_touch = time.monotonic()
        people = self.box.api.call("contacts")
        allowed = {p["name"] for p in people if p["status"] == "accepted"}
        for peer in list(self.box.boxes):
            if peer not in allowed:
                self.box.boxes.pop(peer, None)
        hints = {}
        for peer in sorted(allowed):
            try:
                self.box.sync(peer)
            except UnverifiedContact:
                number = self.box.verify(peer)
                hints[peer] = (
                    f"Compare {number} independently with {peer}. Only if equal, type /verify {number}"
                )
            except ChatError as exc:
                hints[peer] = str(exc)
        return people, hints

    async def poll(self):
        if self.busy:
            return
        self.busy = True
        try:
            self.people, self.hints = await asyncio.to_thread(self.sync)
            self.last_success = time.monotonic()
            if not self.peer and self.people:
                self.peer = self.people[0]["name"]
            if self.direct:
                for peer in list(self.direct.pcs):
                    if peer not in self.box.boxes:
                        await self.direct.drop(peer)
                signals, self.box.signals = self.box.signals, []
                for peer, signal in signals:
                    if peer in self.box.boxes:
                        await self.try_direct(peer, signal)
                if self.peer in self.box.boxes and any(
                    p["name"] == self.peer and p.get("presence") == "online"
                    for p in self.people
                ):
                    await self.try_direct(self.peer, "")
            self.render_thread()
        except RelayResponseError as exc:
            if exc.status == 401:
                self.logout = True
                self.exit(message="Session expired. Sign in again.")
            else:
                self.notice(str(exc))
        except (ChatError, OSError, ValueError) as exc:
            if self.direct and time.monotonic() - self.last_success > 60:
                await self.direct.close()
            self.notice(f"{exc} · Retrying")
        finally:
            self.busy = False

    async def try_direct(self, peer, signal):
        if self.direct:
            try:
                await asyncio.wait_for(self.direct.negotiate(peer, signal), 9)
            except (
                ValueError,
                TypeError,
                AssertionError,
                OSError,
                RuntimeError,
                ChatError,
            ):
                await self.direct.drop(peer)

    def drain(self):
        if not self.direct:
            return
        while not self.direct.events.empty():
            peer, raw = self.direct.events.get_nowait()
            if peer not in self.box.boxes:
                continue
            try:
                mid, body = json.loads(raw)
                if not isinstance(mid, str) or not isinstance(body, str):
                    raise TypeError
                self.box.receive(
                    peer,
                    {
                        "sender": peer,
                        "recipient": self.box.name,
                        "mid": mid,
                        "body": body,
                    },
                )
                self.render_thread()
            except (ValueError, TypeError, ChatError):
                self.notice("Ignored invalid direct message.")

    def render_thread(self, term=""):
        box, peer = self.box, self.peer
        options = self.query_one(OptionList)
        labels = []
        for p in self.people:
            name = p["name"]
            count = box.journal.unread(
                name, clear=name == peer and not self.room and name in box.boxes
            )
            labels.append(
                ("● " if p.get("presence") == "online" else "○ ")
                + name
                + (f" ({count})" if count else "")
            )
        if labels != self.labels:
            self.labels = labels
            options.clear_options().add_options([Text(label) for label in labels])
            options.highlighted = next(
                (i for i, p in enumerate(self.people) if p["name"] == peer), None
            )
        lines = []
        info = "Type /add USERNAME to invite a friend."
        if self.room:
            lines = [
                f"{name}  {visible(body)}"
                for name, body in groups.messages(box, self.room)
            ]
            info = self.room
        elif peer in box.boxes:
            info = peer + (
                " · direct + sync"
                if self.direct and self.direct.ready(peer)
                else " · inbox"
            )
            for row, kind, text in box.history(peer):
                if kind == "media":
                    _, index, count, _ = json.loads(text)
                    if index != count - 1:
                        continue
                    text = "Attachment · /preview or /save NEW_PATH"
                elif kind == "roster":
                    text = "Group updated · /groups"
                elif kind != "text":
                    continue
                state = " · " + row["state"] if row["sender"] == box.name else ""
                lines.append(f"{row['sender']}  {visible(text)}{state}")
        elif peer:
            status = next(
                (p["status"] for p in self.people if p["name"] == peer), "unavailable"
            )
            info = f"/accept {peer}" if status == "incoming" else f"{peer} · {status}"
        lines = [s for s in lines if term.casefold() in s.casefold()][-200:]
        if self.last_lines != lines:
            log = self.query_one(RichLog)
            log.clear()
            for line in lines:
                log.write(Text(line))
            self.last_lines = lines
        self.notice(self.hints.get(peer, info) if not self.room else info)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected):
        self.peer = self.people[event.option_index]["name"]
        self.room = ""
        self.render_thread()
        self.query_one(Input).focus()

    async def attachment(self, cmd, arg):
        if self.room or self.peer not in self.box.boxes:
            raise ChatError("Select a verified contact first.")
        peer = self.peer
        if cmd in ("/media", "/record"):
            data = (
                await asyncio.to_thread(media.record, int(arg))
                if cmd == "/record"
                else await asyncio.to_thread(media.load, arg)
            )
            for chunk in media.chunks(data):
                self.box.queue(peer, chunk, "media")
        else:
            data = media.latest(self.box, peer)
            if cmd == "/save":
                with Path(arg).expanduser().open("xb") as file:
                    file.write(data)
            else:
                self.query_one(RichLog).write(
                    Text(await asyncio.to_thread(media.preview, data))
                )

    async def on_input_submitted(self, event: Input.Submitted):
        self.activity = time.monotonic()
        value = event.value
        if not value:
            return
        cmd, _, arg = value.partition(" ")
        box, peer = self.box, self.peer
        try:
            if cmd in ("/quit", "/logout"):
                self.logout = cmd == "/logout"
                self.exit()
            elif cmd == "/help":
                self.action_help()
            elif cmd in ("/add", "/accept", "/block"):
                action = "request" if cmd == "/add" else cmd[1:]
                target = normalize(arg)
                await asyncio.to_thread(
                    box.api.call, "contacts/" + target, {"action": action}
                )
                if action == "block":
                    box.boxes.pop(target, None)
                    if self.direct:
                        await self.direct.drop(target)
                self.peer = "" if action == "block" else target
                self.room = ""
            elif cmd == "/verify":
                if not arg:
                    raise ChatError("Enter the matching code.")
                await asyncio.to_thread(box.verify, peer, arg)
            elif cmd == "/search":
                self.render_thread(arg)
            elif cmd == "/group":
                title, *users = arg.split()
                groups.configure(box, title, users)
            elif cmd == "/groups":
                self.notice(
                    " · ".join(
                        room
                        for room, (_, users) in groups.rosters(box).items()
                        if box.name in users
                    )
                    or "No groups"
                )
            elif cmd == "/open":
                list(groups.messages(box, arg))
                self.room = arg
                self.render_thread()
            elif cmd in ("/media", "/record", "/preview", "/save"):
                await self.attachment(cmd, arg)
            elif cmd.startswith("/"):
                raise ChatError("Unknown command. Use /help.")
            elif self.room:
                groups.send(box, self.room, value)
                self.render_thread()
            else:
                item = box.queue(peer, value)
                if self.direct:
                    self.direct.send(item)
                self.render_thread()
            event.input.clear()
            if cmd in ("/add", "/block", "/accept", "/verify") or not cmd.startswith(
                "/"
            ):
                self.schedule_poll()
        except (
            ChatError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            EOFError,
            wave.Error,
        ) as exc:
            self.notice(str(exc))
