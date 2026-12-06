"""Run a disposable Mesh listener for a manual cross-platform smoke test."""

import argparse
import asyncio
import os
import re
import secrets
import sys
from contextlib import asynccontextmanager
from ipaddress import IPv4Address
from pathlib import Path
from tempfile import TemporaryDirectory

from mesh.chat import MAX_MESSAGE
from mesh.offline import online_ip

MESSAGE = re.compile(r"\[\d{2}:\d{2}\] [A-Za-z0-9_-]{1,32}: (.*)")
VERIFICATION = re.compile(r"Verification code: \d{8}")
READY = "Waiting for a direct connection"
STARTUP_TIMEOUT = 30
SHUTDOWN_TIMEOUT = 5


class SmokeTestError(Exception):
    """The harness could not complete the requested test."""


@asynccontextmanager
async def mesh_process(*args: str, home: Path):
    # Pass Mesh credentials over stdin only. Leave runner secrets in the parent.
    child_env = {
        name: os.environ[name]
        for name in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR")
        if name in os.environ
    }
    child_env.update(MESH_HOME=str(home), PYTHONIOENCODING="utf-8")
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-u",
        "-m",
        "mesh",
        *args,
        env=child_env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        yield process
    finally:
        if process.stdin is not None:
            process.stdin.close()
        try:
            await asyncio.wait_for(process.communicate(), SHUTDOWN_TIMEOUT)
        except TimeoutError:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass  # The process exited between the returncode check and kill.
            await process.communicate()


async def send(process: asyncio.subprocess.Process, message: str) -> None:
    """Keep stdin open across approval, welcome, and reply messages."""
    assert process.stdin is not None
    process.stdin.write(message.encode("utf-8") + b"\n")
    await process.stdin.drain()


async def listen(
    home: Path, username: str, password: str, bind: str, port: int, deadline: float
) -> bool:
    """Run one session, returning whether the remote client answered its challenge."""
    loop = asyncio.get_running_loop()
    loopback = IPv4Address(bind).is_loopback
    command = "offline" if loopback else "online"
    challenge = secrets.token_hex(8)
    ready = False
    verified = False
    async with mesh_process(
        command, "--bind", bind, "--port", str(port), home=home
    ) as chat:
        assert chat.stdout is not None
        async with asyncio.timeout(STARTUP_TIMEOUT):
            await send(chat, username)
            await send(chat, password)

        try:
            async with asyncio.timeout_at(
                min(deadline, loop.time() + STARTUP_TIMEOUT)
            ) as limit:
                while raw_line := await chat.stdout.readline():
                    line = raw_line.decode("utf-8").strip()
                    if line.startswith("On the other computer run: "):
                        print(line, flush=True)
                    elif line.startswith(READY):
                        ready = True
                        limit.reschedule(deadline)
                        print(line, flush=True)
                    elif VERIFICATION.fullmatch(line):
                        # Only this disposable harness approves automatically. The
                        # remote tester must still compare codes before accepting.
                        print(line, flush=True)
                        await send(chat, "y")
                    elif line.startswith("Connected."):
                        await send(chat, f"Reply exactly: reply {challenge}")
                    elif match := MESSAGE.fullmatch(line):
                        message = match[1]
                        if message == f"reply {challenge}":
                            await send(chat, "Mesh round-trip verified.")
                            verified = True
                            print("Mesh round-trip verified.", flush=True)
                        else:
                            echo = f"Received: {message}".encode()[:MAX_MESSAGE]
                            await send(chat, echo.decode("utf-8", errors="ignore"))
                    elif line.startswith("mesh:"):
                        print(line, flush=True)
                status = await chat.wait()
        except TimeoutError:
            if not ready and loop.time() < deadline:
                raise SmokeTestError("Mesh did not start listening in time.") from None
            return verified
        except ConnectionError:
            # A client can disconnect while an echo is queued for the child.
            status = await asyncio.wait_for(chat.wait(), SHUTDOWN_TIMEOUT)
        if status:
            raise SmokeTestError(f"Mesh listener exited with status {status}.")
        if not ready:
            raise SmokeTestError("Mesh exited before it started listening.")
    return verified


async def run_test(
    bind: str, port: int, seconds: int, minimum_sessions: int, username: str
) -> int:
    password = secrets.token_hex(16)
    completed = 0
    with TemporaryDirectory(prefix="mesh-live-test-") as directory:
        home = Path(directory)
        async with mesh_process("register", home=home) as registration:
            payload = f"{username}\n{password}\n{password}\n".encode()
            await asyncio.wait_for(registration.communicate(payload), STARTUP_TIMEOUT)
            if registration.returncode:
                raise SmokeTestError(
                    f"Temporary account registration failed ({registration.returncode})."
                )

        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        while loop.time() < deadline:
            if await listen(home, username, password, bind, port, deadline):
                completed += 1
            if loop.time() < deadline:
                print("Restarting Mesh listener for the next session.", flush=True)

    if completed < minimum_sessions:
        raise SmokeTestError(
            f"Verified {completed} chat session(s); expected at least {minimum_sessions}."
        )
    return completed


def main(username: str) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", required=True)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--seconds", type=int, default=900)
    parser.add_argument("--min-sessions", type=int, default=1)
    parser.add_argument(
        "--approve-test", action="store_true", help="Opt into disposable test approval."
    )
    args = parser.parse_args()

    try:
        bind = IPv4Address(args.bind)
        if not bind.is_loopback:
            online_ip(str(bind))
            if (
                os.getenv("GITHUB_ACTIONS") != "true"
                or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"
            ):
                parser.error(
                    "Tailscale auto-approval is restricted to GitHub-hosted test runners."
                )
    except ValueError as error:
        parser.error(str(error))
    if not args.approve_test:
        parser.error("--approve-test is required for this disposable listener.")
    if not 0 <= args.port <= 65535 or args.seconds < 1 or args.min_sessions < 1:
        parser.error("Use a valid port, a positive duration, and at least one session.")

    try:
        completed = asyncio.run(
            run_test(str(bind), args.port, args.seconds, args.min_sessions, username)
        )
    except KeyboardInterrupt:
        return 130
    except (SmokeTestError, OSError, TimeoutError, UnicodeError) as error:
        print(f"Live Mesh test failed: {error}", file=sys.stderr)
        return 1

    print(f"Live Mesh test passed with {completed} verified session(s).", flush=True)
    return 0
