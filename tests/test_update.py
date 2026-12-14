"""Exercise updates without publishing releases or touching the real executable."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from email.message import Message
from http.client import HTTPMessage
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from mesh import update
from mesh.chat import ChatError

BINARY = b"fixture binary"
DIGEST = "sha256:" + hashlib.sha256(BINARY).hexdigest()


@pytest.mark.parametrize(
    ("system", "cpu", "expected"),
    [
        ("Windows", "AMD64", "mesh-Windows-X64.exe"),
        ("Darwin", "arm64", "mesh-macOS-ARM64"),
        ("Linux", "x86_64", "mesh-Linux-X64"),
    ],
)
def test_release_names(monkeypatch, system, cpu, expected):
    monkeypatch.setattr(update.platform, "system", lambda: system)
    monkeypatch.setattr(update.platform, "machine", lambda: cpu)
    assert update.asset_name() == expected


@pytest.fixture
def release(tmp_path, monkeypatch):
    target = tmp_path / "Mesh client.exe"
    target.write_bytes(b"original")
    name = update.asset_name()
    asset = {"name": name, "size": len(BINARY), "digest": DIGEST}
    data = {
        "tag_name": "v1.0.0",
        "draft": False,
        "prerelease": False,
        "assets": [asset],
    }

    class GitHub:
        def open(self, url, timeout):
            if url == update.LATEST:
                return io.BytesIO(json.dumps(data).encode())
            assert (
                url
                == f"https://github.com/upendra7470/mesh/releases/download/v1.0.0/{name}"
            )
            return io.BytesIO(BINARY)

    monkeypatch.setattr(update, "build_opener", lambda *_: GitHub())
    return target, data


def test_standalone_replaces_in_place_without_uv(release, monkeypatch):
    target, _ = release
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(target))
    monkeypatch.setattr(update, "version", lambda _: "1.0.0rc1")
    monkeypatch.setattr(
        update.shutil, "which", lambda _: pytest.fail("standalone used uv")
    )
    workers = []
    if sys.platform == "win32":
        replace = update.windows_replace
        monkeypatch.setattr(
            update, "windows_replace", lambda *args: workers.append(replace(*args))
        )
    assert update.update() == 0
    for worker in workers:
        assert worker.wait(timeout=40) == 0
    assert target.read_bytes() == BINARY
    if sys.platform != "win32":
        assert os.access(target, os.X_OK)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows locks running executables")
def test_windows_waits_for_exit(tmp_path):
    target = tmp_path / "mesh test.exe"
    shutil.copyfile(os.environ["ComSpec"], target)
    staged = tmp_path / "new client"
    staged.write_bytes(BINARY)
    with subprocess.Popen(
        [str(target), "/D", "/Q"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL
    ) as busy:
        worker = update.windows_replace(staged, target, DIGEST)
        try:
            with pytest.raises(subprocess.TimeoutExpired):
                worker.wait(timeout=1)
            assert target.read_bytes() != BINARY
        finally:
            busy.communicate(b"exit\r\n", timeout=5)
    assert worker.wait(timeout=40) == 0
    assert target.read_bytes() == BINARY


@pytest.mark.parametrize(
    "change",
    [
        {"digest": None},
        {"digest": "sha256:" + "0" * 64},
        {"size": 1},
        {"size": 300},
        {"name": "wrong-platform"},
    ],
)
def test_invalid_asset_leaves_original_intact(release, change):
    target, data = release
    data["assets"][0].update(change)
    with pytest.raises(ChatError):
        update.standalone(target, "0.9.0")
    assert target.read_bytes() == b"original"
    assert list(target.parent.iterdir()) == [target]


def test_no_downgrade_or_prerelease(release):
    target, data = release
    update.standalone(target, "1.1.0")
    update.standalone(target, "1.0.0")
    data["prerelease"] = True
    with pytest.raises(ChatError):
        update.standalone(target, "0.9.0")
    assert target.read_bytes() == b"original"


def test_no_release(monkeypatch):
    class Empty:
        def open(self, url, timeout):
            raise HTTPError(url, 404, "Not Found", Message(), None)

    monkeypatch.setattr(update, "build_opener", lambda *_: Empty())
    with pytest.raises(ChatError, match="No stable Mesh release"):
        update.latest_release()


def test_uv_update_keeps_main(monkeypatch):
    calls = []

    def run(args, check):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(update.subprocess, "run", run)
    monkeypatch.setattr(update.shutil, "which", lambda name: name)
    assert update.update() == 0
    assert calls[0][:3] == ["uv", "tool", "install"]
    assert calls[0][-1].endswith("upendra7470/mesh.git@main")


@pytest.mark.parametrize(
    "url", ["http://github.com/file", "https://github.com.example.org/file"]
)
def test_rejects_untrusted_redirect(url):
    with pytest.raises(ChatError, match="redirect"):
        update.GitHubRedirect().redirect_request(
            Request(update.LATEST), io.BytesIO(), 302, "", HTTPMessage(), url
        )


def test_replace_failure_preserves_original(release, monkeypatch):
    target, _ = release

    def denied(*args):
        raise PermissionError("locked")

    monkeypatch.setattr(update.os, "replace", denied)
    monkeypatch.setattr(update, "windows_replace", denied)
    with pytest.raises(PermissionError, match="locked"):
        update.standalone(target, "0.9.0")
    assert target.read_bytes() == b"original"
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows replacement helper")
def test_windows_rechecks_staged_file(tmp_path):
    target = tmp_path / "mesh.exe"
    target.write_bytes(b"original")
    staged = tmp_path / "staged"
    staged.write_bytes(b"changed after download")
    worker = update.windows_replace(staged, target, DIGEST)
    assert worker.wait(timeout=40) != 0
    assert target.read_bytes() == b"original"
    assert not staged.exists()
