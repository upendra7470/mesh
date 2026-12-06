"""Drive two real Mesh terminals using a separate, peer-scoped control stream."""

import argparse
import asyncio
import hmac
import json
import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from ipaddress import IPv4Address
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from live_chat import READY, VERIFICATION, SmokeTestError, mesh_process, send

from mesh.chat import MAX_MESSAGE, close
from mesh.offline import online_ip

CHAT_PORT = 8765
CONTROL_PORT = 8766
STEP_TIMEOUT = 35
STARTUP_TIMEOUT = 120
MESSAGE = re.compile(r"\[\d{2}:\d{2}\] ([A-Za-z0-9_-]{1,32}): (.*)")
SCENARIOS = ("Windows hosts", "Windows hosts again", "Linux hosts")


def first_side(side: str) -> bool:
    """Role A coordinates the run. Keep the legacy Windows/Linux CLI working."""
    return side in {"windows", "a"}


def other_side(side: str) -> str:
    return {"windows": "linux", "linux": "windows", "a": "b", "b": "a"}[side]


def payloads(token: str) -> list[str]:
    messages = [
        f"{token} Hello from Mesh",
        f"{token} తెలుగు సందేశం",
        f"{token} Emoji 🧪 🌏 🚀",
        f"""{token} Quotes "' &<>|\\ $ ! [] {{}} :  """,
        f"{token} multiline 1/2: first line",
        f"{token} multiline 2/2: second line",
    ]
    prefix = f"{token} "
    messages.append(prefix + "x" * (MAX_MESSAGE - len(prefix)))
    return messages


async def read_output(process: asyncio.subprocess.Process) -> str:
    assert process.stdout is not None
    line = await process.stdout.readline()
    if not line:
        raise SmokeTestError("Mesh exited unexpectedly.")
    return line.decode("utf-8").removesuffix("\n").removesuffix("\r")


async def wait_for_output(
    process: asyncio.subprocess.Process, pattern: re.Pattern[str]
) -> str:
    while True:
        line = await read_output(process)
        if pattern.search(line):
            return line
        if line.startswith("mesh:"):
            raise SmokeTestError("Mesh reported a CLI error.")


class Control:
    """Compare progress on the authenticated, expected Tailscale peer connection."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer

    async def exchange(self, stage: str, value: str) -> str:
        async with asyncio.timeout(STEP_TIMEOUT):
            self.writer.write(json.dumps([stage, value]).encode() + b"\n")
            await self.writer.drain()
            line = await self.reader.readline()
            if not line:
                raise SmokeTestError(f"Control peer disconnected during {stage}.")
            received = json.loads(line)
            if (
                not isinstance(received, list)
                or len(received) != 2
                or received[0] != stage
                or not isinstance(received[1], str)
            ):
                raise SmokeTestError(f"Unexpected control frame during {stage}.")
            return received[1]


async def verify_control(channel: Control, side: str, key: str) -> None:
    """Authenticate the named runner before trusting codes on the control stream."""
    other = other_side(side)
    local_nonce = secrets.token_hex(16)
    peer_nonce = await channel.exchange("nonce", local_nonce)
    if not re.fullmatch(r"[a-f0-9]{32}", peer_nonce):
        raise SmokeTestError("Invalid control authentication challenge.")
    ordered = (
        (local_nonce, peer_nonce) if first_side(side) else (peer_nonce, local_nonce)
    )
    transcript = f"mesh-cross-platform-v1:{ordered[0]}:{ordered[1]}"

    def proof(role: str) -> str:
        return hmac.digest(
            key.encode(), f"{transcript}:{role}".encode(), "sha256"
        ).hex()

    remote_proof = await channel.exchange("runner-proof", proof(side))
    if not re.fullmatch(r"[a-f0-9]{64}", remote_proof) or not hmac.compare_digest(
        remote_proof, proof(other)
    ):
        raise SmokeTestError("Control peer failed authentication.")


@asynccontextmanager
async def control_connection(
    bind: str, peer: str, side: str, port: int
) -> AsyncIterator[Control]:
    if first_side(side):
        connection: asyncio.Future[Control] = asyncio.get_running_loop().create_future()

        def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            if writer.get_extra_info("peername")[0] != peer or connection.done():
                writer.close()
                return
            connection.set_result(Control(reader, writer))

        server = await asyncio.start_server(accept, bind, port, limit=2048)
        try:
            channel = await asyncio.wait_for(
                asyncio.shield(connection), STARTUP_TIMEOUT
            )
            yield channel
        finally:
            if connection.done():
                await close(connection.result().writer)
            else:
                connection.cancel()
            server.close()
            await server.wait_closed()
    else:
        async with asyncio.timeout(STARTUP_TIMEOUT):
            while True:
                try:
                    reader, writer = await asyncio.wait_for(
                        asyncio.open_connection(
                            peer, port, local_addr=(bind, 0), limit=2048
                        ),
                        3,
                    )
                except (OSError, TimeoutError):
                    await asyncio.sleep(1)
                else:
                    break
        try:
            yield Control(reader, writer)
        finally:
            await close(writer)


async def register(home: Path, username: str, password: str) -> None:
    async with mesh_process("register", home=home) as child:
        data = f"{username}\n{password}\n{password}\n".encode()
        await asyncio.wait_for(child.communicate(data), STEP_TIMEOUT)
        if child.returncode != 0:
            raise SmokeTestError("Temporary Mesh account registration failed.")


async def check_messages(
    chat: asyncio.subprocess.Process, username: str, expected: list[str]
) -> None:
    for message in expected:
        line = await read_output(chat)
        received = MESSAGE.fullmatch(line)
        if received is None or received.groups() != (username, message):
            raise SmokeTestError(
                "A message was missing, duplicated, corrupted, or out of order."
            )


async def session(
    channel: Control,
    home: Path,
    side: str,
    bind: str,
    peer: str,
    port: int,
    password: str,
    index: int,
) -> int:
    is_host = first_side(side) == (index < 2)
    username = f"mesh_{side}"
    other = f"mesh_{other_side(side)}"
    stage = f"session-{index + 1}"
    mode = "offline" if IPv4Address(bind).is_loopback else "online"
    args = (
        (mode, "--bind", bind, "--port", str(port))
        if is_host
        else (mode, peer, "--port", str(port))
    )

    async with asyncio.timeout(STEP_TIMEOUT * 2):
        async with (
            mesh_process(*args, home=home)
            if is_host
            else wait_for_host(channel, stage, args, home) as chat
        ):
            await send(chat, username)
            await send(chat, password)
            if is_host:
                await wait_for_output(chat, re.compile(READY))
                await channel.exchange(f"{stage}-ready", "listening")

            line = await wait_for_output(chat, VERIFICATION)
            code = VERIFICATION.search(line)
            if (
                code is None
                or await channel.exchange(f"{stage}-code", code[0]) != code[0]
            ):
                raise SmokeTestError(
                    "Verification codes differ. Neither side should approve."
                )
            await send(chat, "y")
            await wait_for_output(
                chat, re.compile(rf"Connected\. Chatting with {other}\.")
            )

            token = f"{side}-{secrets.token_hex(8)}"
            other_token = await channel.exchange(f"{stage}-sending", token)
            outgoing = payloads(token)
            incoming = payloads(other_token)

            async def write_batch() -> None:
                for message in outgoing:
                    await send(chat, message)

            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(write_batch())
                tasks.create_task(check_messages(chat, other, incoming))

            challenge = f"ack {other_token}"
            await send(chat, challenge)
            await check_messages(chat, other, [f"ack {token}"])
            await channel.exchange(f"{stage}-received", "verified")
            if not is_host:
                await send(chat, "/quit")
            assert chat.stdout is not None
            stdout = await chat.stdout.read()
            await chat.wait()
            if chat.returncode != 0:
                raise SmokeTestError(f"Mesh exited with status {chat.returncode}.")
            tail = stdout.decode("utf-8").splitlines()
            if any(
                MESSAGE.fullmatch(line) or line.startswith("mesh:") for line in tail
            ):
                raise SmokeTestError(
                    "Unexpected extra messages or a CLI error after exchange."
                )
            await channel.exchange(f"{stage}-closed", "closed")
            return len(outgoing) + 1


@asynccontextmanager
async def wait_for_host(
    channel: Control, stage: str, args: tuple[str, ...], home: Path
) -> AsyncIterator[asyncio.subprocess.Process]:
    if await channel.exchange(f"{stage}-ready", "waiting") != "listening":
        raise SmokeTestError("The test host did not announce readiness.")
    async with mesh_process(*args, home=home) as chat:
        yield chat


async def run(
    side: str,
    bind: str,
    peer: str,
    port: int,
    control_port: int,
    key: str,
    pair: str | None = None,
) -> None:
    start = monotonic()
    rows: list[str] = []
    scenarios = (
        ("Peer A hosts", "Peer A reconnects", "Peer B hosts") if pair else SCENARIOS
    )
    try:
        with TemporaryDirectory(prefix="mesh-cross-platform-") as directory:
            home = Path(directory)
            password = secrets.token_hex(16)
            await register(home, f"mesh_{side}", password)
            async with control_connection(bind, peer, side, control_port) as channel:
                await verify_control(channel, side, key)
                for index, scenario in enumerate(scenarios):
                    print(f"Running {scenario}", flush=True)
                    count = await session(
                        channel, home, side, bind, peer, port, password, index
                    )
                    rows.append(
                        f"| {scenario} | PASS | PASS | {count} / {count} | Exact, including Unicode |"
                    )
                    print(
                        f"{scenario}: verified {count} sent and {count} received",
                        flush=True,
                    )
    finally:
        await asyncio.to_thread(
            write_summary, side, rows, monotonic() - start, scenarios, pair
        )


def write_summary(
    side: str,
    rows: list[str],
    seconds: float,
    scenarios: tuple[str, ...],
    pair: str | None,
) -> None:
    report = os.getenv("GITHUB_STEP_SUMMARY")
    if report:
        overall = "PASS" if len(rows) == len(scenarios) else "FAIL"
        with Path(report).open("a", encoding="utf-8") as summary:
            summary.write(
                f"## Mesh messaging — {pair or 'windows-linux'} / {side}: {overall}\n\n"
                "| Connection | Authentication | Code match | Sent / received | Integrity |\n"
                "| --- | --- | --- | --- | --- |\n"
            )
            summary.writelines(
                (
                    rows[index]
                    if index < len(rows)
                    else f"| {scenario} | Unverified | Unverified | — | — |"
                )
                + "\n"
                for index, scenario in enumerate(scenarios)
            )
            summary.write(
                f"\nReconnection: {'PASS' if len(rows) >= 2 else 'unverified'}. "
                f"Sessions: {len(rows)}/{len(scenarios)}. Duration: {seconds:.1f}s.\n"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--side", choices=("windows", "linux", "a", "b"), required=True)
    parser.add_argument(
        "--pair", help="Platform combination label for the job summary."
    )
    parser.add_argument("--bind", required=True)
    parser.add_argument("--peer", required=True)
    parser.add_argument("--port", type=int, default=CHAT_PORT)
    parser.add_argument("--control-port", type=int, default=CONTROL_PORT)
    parser.add_argument("--approve-test", action="store_true")
    args = parser.parse_args()
    bind, peer = IPv4Address(args.bind), IPv4Address(args.peer)
    if not (bind.is_loopback and peer.is_loopback):
        online_ip(str(bind))
        online_ip(str(peer))
        if (
            os.getenv("GITHUB_ACTIONS") != "true"
            or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"
        ):
            parser.error("Tailscale tests require GitHub-hosted runners.")
    if not args.approve_test:
        parser.error("Explicit test approval is required.")
    if (
        not (1 <= args.port <= 65535 and 1 <= args.control_port <= 65535)
        or args.port == args.control_port
    ):
        parser.error("Use two distinct TCP ports from 1 to 65535.")
    key = os.environ.pop("MESH_SMOKE_KEY", "")
    if not key:
        parser.error("A disposable control authentication key is required.")
    asyncio.run(
        run(
            args.side,
            str(bind),
            str(peer),
            args.port,
            args.control_port,
            key,
            args.pair,
        )
    )


if __name__ == "__main__":
    main()
