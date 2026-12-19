"""Exercise the updater with the actual native build before publishing it."""

import hashlib
import os
import subprocess
import sys
import tempfile
import time
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

from mesh import update


def main() -> None:
    binary = Path(sys.argv[1]).resolve()
    current = version("mesh-lan")
    with binary.open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    asset = {
        "name": update.asset_name(),
        "size": binary.stat().st_size,
        "digest": "sha256:" + checksum,
    }
    assert binary.name == asset["name"]
    release = {"tag_name": "v" + current, "assets": [asset]}
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / ("mesh.exe" if os.name == "nt" else "mesh")
        target.write_bytes(b"old client")
        with (
            patch.object(update, "latest_release", return_value=release),
            patch.object(update, "build_opener") as opener,
            binary.open("rb") as stream,
        ):
            opener.return_value.open.return_value = stream
            update.standalone(target, "0.9.0")
        deadline = time.monotonic() + 40
        while target.stat().st_size != asset["size"] and time.monotonic() < deadline:
            time.sleep(0.2)
        result = subprocess.check_output([target, "--version"], timeout=30, text=True)
        assert result.strip() == f"mesh {current}"
    print(f"Verified upgrade to {current} on {binary.name}")


if __name__ == "__main__":
    main()
