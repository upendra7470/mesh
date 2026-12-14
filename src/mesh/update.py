"""Update a uv tool or replace the standalone client in its current directory."""

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from http.client import HTTPException
from importlib.metadata import version
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from packaging.version import Version

from mesh.chat import ChatError

REPO = "upendra7470/mesh"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
MAX_SIZE = 256 * 1024 * 1024


def asset_name() -> str:
    """Match the release workflow's runner.os and runner.arch names."""
    system = {"Darwin": "macOS", "Windows": "Windows", "Linux": "Linux"}.get(
        platform.system()
    )
    arch = {"amd64": "X64", "x86_64": "X64", "arm64": "ARM64", "aarch64": "ARM64"}.get(
        platform.machine().lower()
    )
    if not system or not arch:
        raise ChatError("No standalone build for this platform.")
    suffix = ".exe" if system == "Windows" else ""
    return f"mesh-{system}-{arch}{suffix}"


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in {
            "github.com",
            "api.github.com",
            "release-assets.githubusercontent.com",
            "objects.githubusercontent.com",
        }:
            raise ChatError("Unexpected release download redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def latest_release() -> dict:
    try:
        with build_opener(GitHubRedirect()).open(LATEST, timeout=15) as response:
            raw = response.read(1_048_577)
    except HTTPError as error:
        if error.code == 404:
            raise ChatError(
                "No stable Mesh release is available. Your executable is unchanged."
            ) from error
        raise
    if len(raw) > 1_048_576:
        raise ChatError("Oversized release metadata.")
    data = json.loads(raw)
    if (
        not isinstance(data, dict)
        or data.get("draft") is not False
        or data.get("prerelease") is not False
    ):
        raise ChatError("Expected a published stable Mesh release.")
    return data


def download(url: str, target: Path, size: int, digest: str) -> Path:
    """Stage in the installation directory so replacement stays on one volume."""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest) or not 0 < size <= MAX_SIZE:
        raise ChatError("Missing or invalid release size or SHA-256 digest.")
    checksum = hashlib.sha256()
    staged = None
    try:
        with (
            build_opener(GitHubRedirect()).open(url, timeout=30) as response,
            tempfile.NamedTemporaryFile(
                dir=target.parent, prefix=".mesh-", delete=False
            ) as output,
        ):
            staged = Path(output.name)
            received = 0
            while chunk := response.read(1024 * 1024):
                received += len(chunk)
                if received > size:
                    raise ChatError("Release download exceeds expected size.")
                output.write(chunk)
                checksum.update(chunk)
        if received != size or "sha256:" + checksum.hexdigest() != digest:
            raise ChatError(
                "Release integrity check failed. Your executable is unchanged."
            )
        return staged
    except BaseException:
        if staged is not None:
            staged.unlink(missing_ok=True)
        raise


# Windows locks the running executable. Retry the atomic replacement after
# Mesh and the PyInstaller bootloader exit. Paths are data, never shell code.
WINDOWS_REPLACE = r"""
$ErrorActionPreference = 'Stop'
try {
    $source = $env:MESH_STAGED
    $target = $env:MESH_TARGET
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            # Windows can rename a running image but cannot open it for writing.
            $handle = [IO.File]::Open($target, 'Open', 'ReadWrite', 'None')
            $handle.Dispose()
            $stream = [IO.File]::OpenRead($source)
            try {
                $sha = [Security.Cryptography.SHA256]::Create()
                try { $hash = [BitConverter]::ToString($sha.ComputeHash($stream)) }
                finally { $sha.Dispose() }
            } finally { $stream.Dispose() }
            if ($hash.Replace('-', '') -ne $env:MESH_HASH) {
                throw 'Staged Mesh update changed.'
            }
            $backup = $source + '.bak'
            [IO.File]::Replace($source, $target, $backup)
            break
        } catch [System.IO.IOException], [System.UnauthorizedAccessException] {
            if ($i -eq 59) { throw }
        }
    }
    # Once the swap succeeds, retry only cleanup if the old image is still locked.
    for ($i = 0; $i -lt 60; $i++) {
        try {
            [IO.File]::Delete($backup)
            break
        } catch [System.IO.IOException], [System.UnauthorizedAccessException] {
            if ($i -eq 59) { throw }
            Start-Sleep -Milliseconds 500
        }
    }
    [Console]::WriteLine('Mesh updated. Run mesh --version to verify.')
} finally {
    if ([IO.File]::Exists($source)) { [IO.File]::Delete($source) }
}
"""


def windows_replace(staged: Path, target: Path, digest: str) -> subprocess.Popen:
    shell = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    return subprocess.Popen(
        [str(shell), "-NoProfile", "-NonInteractive", "-Command", WINDOWS_REPLACE],
        env={
            **os.environ,
            "MESH_STAGED": str(staged),
            "MESH_TARGET": str(target),
            "MESH_HASH": digest.removeprefix("sha256:"),
        },
        stdin=subprocess.DEVNULL,
    )


def standalone(target: Path, installed: str) -> None:
    release = latest_release()
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ChatError("Expected a stable vMAJOR.MINOR.PATCH release tag.")
    if Version(tag[1:]) <= Version(installed):
        print(f"Mesh {installed} is up to date.")
        return
    name = asset_name()
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ChatError("Invalid release asset list.")
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == name]
    if len(matches) != 1:
        raise ChatError(f"Expected one {name} asset in release {tag}.")
    asset = matches[0]
    digest, size = asset.get("digest"), asset.get("size")
    if not isinstance(digest, str) or type(size) is not int:
        raise ChatError("Release asset is missing its digest or size.")
    url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
    staged = download(url, target, size, digest)
    try:
        if sys.platform == "win32":
            windows_replace(staged, target, digest)
            print(
                f"Mesh {tag} staged. Close other Mesh windows and wait for confirmation."
            )
        else:
            staged.chmod(0o755)
            os.replace(staged, target)
            print(f"Updated Mesh to {tag}.")
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def update() -> int:
    if getattr(sys, "frozen", False):
        try:
            standalone(Path(sys.executable).resolve(), version("mesh-lan"))
        except (HTTPException, OSError) as error:
            raise ChatError(f"Standalone update failed: {error}") from error
        return 0
    uv = shutil.which("uv")
    if not uv or not shutil.which("git"):
        raise ChatError(
            "Install uv and Git to update from main, or reinstall from a newer wheel."
        )
    package = f"mesh-lan @ git+https://github.com/{REPO}.git@main"
    return subprocess.run(
        [uv, "tool", "install", "--reinstall", "--python", "3.12", package], check=False
    ).returncode
