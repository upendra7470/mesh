import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


@asynccontextmanager
async def mesh(*args: str) -> AsyncIterator[asyncio.subprocess.Process]:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "mesh",
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        yield process
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def read_output(process: asyncio.subprocess.Process) -> bytes:
    assert process.stdout is not None
    return await asyncio.wait_for(process.stdout.readline(), 8)


async def type_line(process: asyncio.subprocess.Process, line: bytes) -> None:
    assert process.stdin is not None
    process.stdin.write(line + b"\n")
    await process.stdin.drain()


def test_two_way_chat_and_disconnect() -> None:
    async def run() -> None:
        async with mesh("chat") as host:
            invite = (await read_output(host)).removeprefix(b"Invite: ").strip()
            assert b"Waiting" in await read_output(host)

            endpoint, fingerprint, token = invite.split(b"/")
            for bad_invite, expected_error in [
                (b"/".join([endpoint, b"0" * 64, token]), b"certificate"),
                (b"/".join([endpoint, fingerprint, b"A" * 32]), b"declined"),
            ]:
                async with mesh("join") as rejected:
                    _, errors = await asyncio.wait_for(
                        rejected.communicate(bad_invite + b"\n"), 8
                    )
                    assert rejected.returncode == 1
                    assert expected_error in errors

            async with mesh("join") as guest:
                await type_line(guest, invite)
                assert b"Connected" in await read_output(host)
                assert b"Connected" in await read_output(guest)
                await type_line(guest, b"hello laptop")
                await type_line(host, b"hello desktop")
                assert await read_output(host) == b"Peer: hello laptop\n"
                assert await read_output(guest) == b"Peer: hello desktop\n"
                await type_line(host, b"/quit")
                assert await read_output(guest) == b"Peer disconnected.\n"
                assert await asyncio.wait_for(host.wait(), 8) == 0
                assert await asyncio.wait_for(guest.wait(), 8) == 0

    asyncio.run(run())
