"""Run the same coordinated runner scripts over a local test connection."""

import asyncio
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "cross_platform_chat.py"


@pytest.mark.parametrize(
    ("roles", "matching_key"),
    [(("windows", "linux"), True), (("windows", "linux"), False), (("a", "b"), True)],
)
def test_two_workers_exchange_all_messages(
    tmp_path: Path, roles: tuple[str, str], matching_key: bool
) -> None:
    async def run() -> None:
        with socket.socket() as chat, socket.socket() as control:
            chat.bind(("127.0.0.1", 0))
            control.bind(("127.0.0.1", 0))
            port = str(chat.getsockname()[1])
            control_port = str(control.getsockname()[1])
        workers = []
        try:
            for side in roles:
                summary = tmp_path / f"{side}.md"
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    str(SCRIPT),
                    "--side",
                    side,
                    "--pair",
                    "macos-macos" if roles[0] == "a" else "windows-linux",
                    "--bind",
                    "127.0.0.1",
                    "--peer",
                    "127.0.0.1",
                    "--port",
                    port,
                    "--control-port",
                    control_port,
                    "--approve-test",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env={
                        **os.environ,
                        "GITHUB_STEP_SUMMARY": str(summary),
                        "MESH_SMOKE_KEY": (
                            "disposable-loopback-test-key"
                            if matching_key or side == "windows"
                            else "different-loopback-test-key"
                        ),
                    },
                )
                workers.append((proc, summary))
            async with asyncio.timeout(40):
                streams = await asyncio.gather(
                    *(proc.communicate() for proc, _ in workers)
                )
            for (proc, summary), (output, _) in zip(workers, streams, strict=True):
                report = summary.read_text(encoding="utf-8")
                if matching_key:
                    assert proc.returncode == 0, output.decode(errors="replace")
                    assert report.count("8 / 8") == 3
                    assert "Reconnection: PASS" in report
                else:
                    assert proc.returncode != 0
                    assert b"Control peer failed authentication" in output
                    assert "8 / 8" not in report
                assert b"Verification code:" not in output
        finally:
            for proc, _ in workers:
                if proc.returncode is None:
                    proc.kill()
                    await proc.communicate()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("bind", "peer", "extra", "error"),
    [
        ("127.0.0.1", "127.0.0.1", (), "Explicit test approval is required"),
        (
            "100.64.1.2",
            "100.64.1.3",
            ("--approve-test",),
            "require GitHub-hosted runners",
        ),
    ],
)
def test_approval_is_guarded(
    bind: str, peer: str, extra: tuple[str, ...], error: str
) -> None:
    env = {**os.environ, "GITHUB_ACTIONS": "false", "RUNNER_ENVIRONMENT": ""}
    run = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--side",
            "windows",
            "--bind",
            bind,
            "--peer",
            peer,
            *extra,
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert run.returncode == 2
    assert error in run.stderr
