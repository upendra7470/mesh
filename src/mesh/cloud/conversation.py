"""Session-only message index. Remote actions can change only the sender's entries."""

from dataclasses import dataclass, field


@dataclass
class Entry:
    mine: bool
    text: str
    reactions: dict[bool, str] = field(default_factory=dict)
    deleted: bool = False


class Conversation:
    def __init__(self):
        self.items: dict[str, Entry] = {}

    def add(self, mid: str, text: str, *, mine: bool):
        if mid in self.items:
            return
        if len(self.items) >= 500:
            self.items.pop(next(iter(self.items)))
        self.items[mid] = Entry(mine, text)

    def search(self, term: str) -> list[str]:
        return [
            f"{mid[:8]} {'You' if entry.mine else 'Peer'} · {entry.text} {' '.join(entry.reactions.values())}"
            for mid, entry in self.items.items()
            if not entry.deleted and term.casefold() in entry.text.casefold()
        ][-20:]

    def match(self, prefix: str) -> str:
        hits = [
            key
            for key in self.items
            if key.startswith(prefix) and not self.items[key].deleted
        ]
        if not prefix or len(hits) != 1:
            raise ValueError("Choose one message ID from /search.")
        return hits[0]

    def apply(self, code: str, mid: str, text: str, *, mine: bool) -> str:
        item = self.items.get(mid)
        if item is None or item.deleted:
            raise ValueError("Message unavailable.")
        if code == "R" and 0 < len(text) <= 16:
            item.reactions[mine] = text
            return f"Reacted to {mid[:8]} · {text}"
        if item.mine != mine:
            raise ValueError("Only the sender can change a message.")
        if code == "E" and text:
            item.text = text
            return f"Edited {mid[:8]} · {text}"
        if code == "D" and not text:
            item.deleted = True
            item.text = ""
            item.reactions.clear()
            return f"Deleted {mid[:8]}"
        raise ValueError("Invalid conversation action.")


def visible(text: str) -> str:
    """Keep remote terminal control sequences inert."""
    return "".join(char if char.isprintable() else " " for char in text)


def session_command(text: str) -> bool:
    return text.partition(" ")[0] in {"/search", "/edit", "/delete", "/react", "/reply"}
