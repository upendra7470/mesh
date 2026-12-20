"""Smoke-test the standalone client against an isolated local relay."""

import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from test_cloud import local_relay

from mesh.cloud.cli import register_on_relay
from mesh.cloud.client import API


def check(binary: Path):
    with tempfile.TemporaryDirectory() as root, local_relay(Path(root)) as origin:
        os.environ["MESH_HOME"] = root
        password = secrets.token_urlsafe(24)
        register_on_relay(API(origin), "smoke", password)
        env = {
            **os.environ,
            "MESH_CLOUD_URL": origin,
            "TEXTUAL_PRESS": "ctrl+q",
            "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
        }
        result = subprocess.run(
            [str(binary.resolve()), "inbox"],
            input=f"smoke\n{password}\n".encode(),
            env=env,
            capture_output=True,
            check=False,
            timeout=45,
        )
        if result.returncode or not list(Path(root).rglob("inbox.sqlite3")):
            raise RuntimeError(
                f"Native inbox failed to open (exit {result.returncode})"
            )


if __name__ == "__main__":
    check(Path(sys.argv[1]))
