import asyncio
import re
from pathlib import Path

import pytest

from mesh import lobby
from mesh.chat import MAX_MESSAGE, connect, host_context, read_line, send_line


@pytest.mark.parametrize("answer", ["y", "n", "silent"])
def test_pairing_requires_approval(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: str,
) -> None:
    async def run() -> None:
        context, fingerprint = host_context(tmp_path)
        loop = asyncio.get_running_loop()
        incoming: asyncio.Future[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = (
            loop.create_future()
        )

        def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            incoming.set_result((reader, writer))

        exchanged = []

        async def chat(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter, _sender: str
        ) -> None:
            await send_line(writer, b"hello")
            exchanged.append(await read_line(reader))

        async def approve(value: str) -> str:
            if value == "silent":
                return await loop.create_future()
            return value

        if answer == "silent":
            monkeypatch.setattr(lobby, "PAIR_TIMEOUT", 0.2)
        monkeypatch.setattr(lobby, "conversation", chat)
        async with await asyncio.start_server(
            accept, "127.0.0.1", 0, ssl=context, limit=MAX_MESSAGE
        ) as server:
            port = server.sockets[0].getsockname()[1]
            guest = await connect("127.0.0.1", port, fingerprint)
            host = await asyncio.wait_for(incoming, 5)
            await asyncio.wait_for(
                asyncio.gather(
                    lobby.pair(*host, asyncio.create_task(approve("y"))),
                    lobby.pair(*guest, asyncio.create_task(approve(answer))),
                ),
                5,
            )
        assert exchanged == ([b"hello", b"hello"] if answer == "y" else [])

    asyncio.run(run())
    output = capsys.readouterr().out
    if answer == "silent":
        assert "Chat approval timed out." in output
    codes = re.findall(r"Verification code: (\d{8})", output)
    assert len(codes) == 2 and codes[0] == codes[1]
