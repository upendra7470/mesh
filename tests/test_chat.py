import asyncio
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path


@asynccontextmanager
async def mesh(
    *args: str, home: Path | None = None
) -> AsyncIterator[asyncio.subprocess.Process]:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "mesh",
        *args,
        env={**os.environ, "MESH_HOME": str(home)} if home is not None else None,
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
    line = await asyncio.wait_for(process.stdout.readline(), 8)
    # Windows writes CRLF to the pipe. Compare the same line content on all OSes.
    return line.replace(b"\r\n", b"\n")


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


def test_two_local_accounts_chat(tmp_path: Path) -> None:
    async def until(process: asyncio.subprocess.Process, expected: bytes) -> bytes:
        async with asyncio.timeout(8):
            while line := await read_output(process):
                if expected in line:
                    return line
        raise AssertionError(f"Mesh exited before printing {expected!r}")

    async def run() -> None:
        for user in (b"alice", b"bob"):
            async with mesh("register", home=tmp_path) as registration:
                output, errors = await asyncio.wait_for(
                    registration.communicate(
                        user + b"\ntest-password\ntest-password\n"
                    ),
                    8,
                )
                assert registration.returncode == 0, errors
                assert b"Account created" in output

        async with mesh("start", "--local", home=tmp_path) as rejected:
            _, errors = await asyncio.wait_for(
                rejected.communicate(b"alice\nwrong\n"), 8
            )
            assert rejected.returncode == 1
            assert b"Incorrect username or password" in errors

        async with (
            mesh("start", "--local", home=tmp_path) as first,
            mesh("start", "--local", home=tmp_path) as second,
        ):
            for process, lines in (
                (first, [b"alice", b"test-password"]),
                (second, [b"bob", b"test-password"]),
            ):
                for line in lines:
                    await type_line(process, line)
                await until(process, b"q to quit")

            await type_line(first, b"")
            await until(first, b"  1. bob\n")
            await type_line(first, b"1")
            await until(second, b"Incoming chat request from alice.")
            expected = b"Verification code:"
            assert await until(first, expected) == await until(second, expected)
            await type_line(first, b"y")
            await type_line(second, b"y")
            await until(first, b"Connected. Chatting with bob.")
            await until(second, b"Connected. Chatting with alice.")
            await type_line(first, b"/who")
            await until(first, b"Chatting with bob.")
            await type_line(second, b"/help")
            await until(second, b"/quit ends the chat.")
            await type_line(first, b"Hi Bob")
            assert (await until(second, b"alice: Hi Bob")).startswith(b"[")
            await type_line(second, b"Hi Alice")
            assert (await until(first, b"bob: Hi Alice")).startswith(b"[")
            await type_line(first, b"/quit")
            assert await asyncio.wait_for(first.wait(), 8) == 0
            assert await asyncio.wait_for(second.wait(), 8) == 0

    asyncio.run(run())


def test_offline_chat_with_separate_account_stores(tmp_path: Path) -> None:
    from mesh.accounts import Accounts

    host_home = tmp_path / "host"
    guest_home = tmp_path / "guest"
    Accounts(host_home).register("alice", "test-password")
    Accounts(guest_home).register("bob", "test-password")

    async def sign_in(process: asyncio.subprocess.Process, name: bytes) -> None:
        await type_line(process, name)
        await type_line(process, b"test-password")

    async def run() -> None:
        async with mesh(
            "offline", "--bind", "127.0.0.1", "--port", "0", home=host_home
        ) as host:
            await sign_in(host, b"alice")
            instructions = await read_output(host)
            assert b"mesh offline 127.0.0.1 --port " in instructions
            port = instructions.split()[-1].decode("ascii")
            assert b"Waiting" in await read_output(host)

            async with mesh(
                "offline", "127.0.0.1", "--port", port, home=guest_home
            ) as guest:
                await sign_in(guest, b"bob")
                host_code = await read_output(host)
                guest_code = await read_output(guest)
                assert host_code.startswith(b"Verification code:")
                assert host_code == guest_code.removeprefix(b"Username: ")
                for process in (host, guest):
                    assert b"If it matches" in await read_output(process)
                    await type_line(process, b"y")
                assert b"Chatting with bob." in await read_output(host)
                assert b"Chatting with alice." in await read_output(guest)
                await type_line(guest, b"hello offline")
                assert b"bob: hello offline" in await read_output(host)
                await type_line(host, b"hi bob")
                assert b"alice: hi bob" in await read_output(guest)
                await type_line(host, b"/quit")
                assert await asyncio.wait_for(host.wait(), 8) == 0
                assert await asyncio.wait_for(guest.wait(), 8) == 0

    asyncio.run(run())


def test_interrupted_prompt_hands_input_to_next_prompt(monkeypatch):
    import queue
    import threading

    from mesh.chat import terminal_line

    lines = queue.Queue()
    started = threading.Event()

    class Input:
        def readline(self):
            started.set()
            return lines.get(timeout=5)

    monkeypatch.setattr("sys.stdin", Input())

    async def check():
        prompt = asyncio.create_task(terminal_line())
        assert await asyncio.to_thread(started.wait, 2)
        prompt.cancel()
        await asyncio.gather(prompt, return_exceptions=True)
        lines.put("first\n")
        lines.put("second\n")
        assert await asyncio.wait_for(terminal_line(), 2) == "first\n"
        assert await asyncio.wait_for(terminal_line(), 2) == "second\n"

    asyncio.run(check())
