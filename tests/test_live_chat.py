"""Exercise the manual messaging harness without a VPN or external machines."""

import asyncio
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


async def read_until(process: asyncio.subprocess.Process, text: bytes) -> bytes:
    assert process.stdout is not None
    async with asyncio.timeout(10):
        while line := await process.stdout.readline():
            if text in line:
                return line.strip()
    raise AssertionError(f"Process exited before printing {text!r}")


async def write_line(process: asyncio.subprocess.Process, text: bytes) -> None:
    assert process.stdin is not None
    process.stdin.write(text + b"\n")
    await process.stdin.drain()


async def start_harness(
    platform: str, seconds: int, minimum: int
) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        sys.executable,
        str(ROOT / "scripts" / f"{platform}_chat.py"),
        "--bind",
        "127.0.0.1",
        "--port",
        "0",
        "--seconds",
        str(seconds),
        "--min-sessions",
        str(minimum),
        "--approve-test",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )


async def reap(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        process.kill()
        await process.communicate()


@pytest.mark.parametrize("platform", ["windows", "linux"])
def test_live_harness_restarts_and_verifies_two_sessions(
    tmp_path: Path, platform: str
) -> None:
    async def run() -> None:
        listen_seconds = 16
        harness = await start_harness(platform, listen_seconds, 2)
        try:
            for username in (b"alice", b"bob_test"):
                instruction = await read_until(harness, b"mesh offline 127.0.0.1")
                port = instruction.split()[-1].decode("ascii")
                await read_until(harness, b"Waiting for a direct connection")
                env = {
                    **os.environ,
                    "MESH_HOME": str(tmp_path),
                    "PYTHONIOENCODING": "utf-8",
                }
                registration = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "mesh",
                    "register",
                    env=env,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                payload = username + b"\ntest-password\ntest-password\n"
                output, _ = await asyncio.wait_for(
                    registration.communicate(payload), 10
                )
                assert registration.returncode == 0, output

                peer = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "mesh",
                    "offline",
                    "127.0.0.1",
                    "--port",
                    port,
                    env=env,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                try:
                    await write_line(peer, username)
                    await write_line(peer, b"test-password")
                    host_code, client_code = await asyncio.gather(
                        read_until(harness, b"Verification code:"),
                        read_until(peer, b"Verification code:"),
                    )
                    assert client_code.endswith(host_code)
                    await write_line(peer, b"y")
                    instruction = await read_until(peer, b"Reply exactly:")
                    challenge = re.search(rb"reply [a-f0-9]{16}$", instruction)
                    assert challenge is not None
                    await write_line(peer, b"hello")
                    await read_until(peer, b"Received: hello")
                    await write_line(peer, challenge[0])
                    await read_until(peer, b"Mesh round-trip verified.")
                    await read_until(harness, b"Mesh round-trip verified.")
                    await write_line(peer, b"/quit")
                    assert await asyncio.wait_for(peer.wait(), 10) == 0
                finally:
                    await reap(peer)

            # The listener can use its full window and then spend five seconds reaping the last child.
            output, _ = await asyncio.wait_for(
                harness.communicate(), listen_seconds + 15
            )
            assert harness.returncode == 0, output
            assert b"2 verified session(s)" in output
        finally:
            await reap(harness)

    asyncio.run(run())


def test_live_harness_fails_if_no_messages_are_exchanged() -> None:
    async def run() -> None:
        harness = await start_harness("linux", 2, 1)
        try:
            output, _ = await asyncio.wait_for(harness.communicate(), 10)
            assert harness.returncode == 1
            assert b"Verified 0 chat session(s)" in output
        finally:
            await reap(harness)

    asyncio.run(run())
