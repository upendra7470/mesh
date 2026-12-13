"""Optional Textual conversation view for an already verified cloud session."""

from datetime import datetime
from typing import ClassVar, Protocol

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import BindingType
from textual.widgets import Footer, Header, Input, RichLog, Static
from websockets.exceptions import ConnectionClosed

from mesh.chat import ChatError
from mesh.cloud.client import visible
from mesh.cloud.transport import ESCAPE, MAX_TEXT, escape_text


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
    BINDINGS: ClassVar[list[BindingType]] = [("ctrl+q", "quit", "Leave")]

    def __init__(self, peer: str, stream: ChatStream) -> None:
        super().__init__()
        self.title = f"Mesh Cloud · {peer}"
        self.peer = peer
        self.stream = stream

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
                self.show_message(
                    self.peer, (await self.stream.receive()).removeprefix(ESCAPE)
                )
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
            await self.stream.send(escape_text(message))
        except (ConnectionClosed, ChatError, OSError):
            self.disconnected()
            return
        self.show_message("You", message)
        event.input.clear()
