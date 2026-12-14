"""Optional Textual conversation view for an already verified cloud session."""

import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import ClassVar, Protocol

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import BindingType
from textual.widgets import Footer, Header, Input, RichLog, Static
from websockets.exceptions import ConnectionClosed, ConnectionClosedError

from mesh.chat import ChatError
from mesh.cloud.client import visible
from mesh.cloud.conversation import session_command
from mesh.cloud.delivery import Delivery
from mesh.cloud.transfers import Files
from mesh.cloud.transport import MAX_TEXT, escape_text


class ChatStream(Protocol):
    async def send(self, text: str) -> None: ...
    async def receive(self) -> str: ...


class ChatBox(App[None]):
    """A keyboard-first single-conversation view."""

    CSS = """
    Screen { layout: vertical; }
    #connection { padding: 0 1; background: $boost; color: $text; }
    RichLog { height: 1fr; border: round $primary; padding: 0 1; }
    Input { dock: bottom; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        ("ctrl+q", "quit", "Leave"),
        ("f2", "palette_mode", "Theme"),
        ("f3", "find_text", "Search"),
        ("f4", "alerts", "Alerts"),
    ]

    def __init__(self, peer: str, stream: ChatStream) -> None:
        super().__init__()
        self.title = f"Mesh Cloud · {peer}"
        self.peer = peer
        self.interrupted = False
        self.alerts = os.getenv("MESH_NOTIFICATIONS") == "1"
        self.last_alert = 0.0
        self.stream = stream
        self.storage = tempfile.TemporaryDirectory()
        self.files = Files(
            stream,
            Path(self.storage.name),
            lambda message: self.show_message("Mesh", message),
        )

    def action_palette_mode(self) -> None:
        self.theme = (
            "textual-dark" if self.theme == "textual-light" else "textual-light"
        )

    def action_find_text(self) -> None:
        field = self.query_one(Input)
        if field.value:
            self.notify("Finish your draft before searching.")
            return
        field.focus()
        field.value = "/search "
        field.cursor_position = len(field.value)

    def action_alerts(self) -> None:
        self.alerts = not self.alerts
        self.notify("Terminal alerts enabled" if self.alerts else "Terminal alerts off")

    def incoming_alert(self) -> None:
        # OSC 9 is supported by some desktop terminals. Never interpolate peer input.
        now = time.monotonic()
        if (
            self.alerts
            and not self.app_focus
            and sys.stdout.isatty()
            and now - self.last_alert >= 5
        ):
            sys.stdout.write("\x1b]9;Mesh: New message\x07")
            sys.stdout.flush()
            self.last_alert = now

    def on_unmount(self) -> None:
        self.storage.cleanup()

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Internet · Verified TLS 1.3", id="connection")
        yield RichLog(wrap=True, markup=False, max_lines=500)
        yield Footer()
        yield Input(
            placeholder=f"Message {self.peer} · Enter to send", max_length=MAX_TEXT
        )

    def on_mount(self) -> None:
        self.query_one(Input).focus()
        self.run_worker(self.read_messages())
        if isinstance(self.stream, Delivery):
            self.stream.notify = lambda message: self.show_message("Mesh", message)
            self.run_worker(self.retry_messages())

    async def retry_messages(self) -> None:
        if isinstance(self.stream, Delivery):
            try:
                await self.stream.retry()
            except (ConnectionClosed, OSError, ChatError):
                self.interrupted = True
                self.exit()

    def show_message(self, name: str, message: str) -> None:
        line = Text(f"{datetime.now():%H:%M}  ", style="dim")
        line.append(f"{name}  ", style="bold")
        line.append(visible(message))
        self.query_one(RichLog).write(line)

    def disconnected(self) -> None:
        self.query_one(Input).disabled = True
        self.query_one("#connection", Static).update(
            "Disconnected · Ctrl+Q to leave and start a new session"
        )

    async def read_messages(self) -> None:
        try:
            while True:
                message = await self.files.receive(await self.stream.receive())
                if message is not None:
                    self.show_message(self.peer, message)
                    self.incoming_alert()
        except (ConnectionClosedError, ConnectionError, TimeoutError):
            self.interrupted = True
            self.exit()
            return
        except (ConnectionClosed, ChatError, OSError, ValueError):
            self.disconnected()

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        message = event.value
        if message == "/quit":
            self.exit()
            return
        if not message:
            return
        if len(message.encode()) > MAX_TEXT:
            self.query_one("#connection", Static).update(
                "Message exceeds 4,096 UTF-8 bytes."
            )
            return
        try:
            if await self.files.command(message):
                event.input.clear()
                return
            if isinstance(self.stream, Delivery):
                if await self.stream.command(message):
                    event.input.clear()
                    return
                await self.stream.send_text(message)
            else:
                if session_command(message):
                    self.notify("Message commands require an updated peer.")
                    return
                await self.stream.send(escape_text(message))
        except (ConnectionClosedError, ConnectionError, TimeoutError):
            self.interrupted = True
            self.exit()
            return
        except (ConnectionClosed, ChatError, OSError):
            self.disconnected()
            return
        self.show_message("You", message)
        event.input.clear()
