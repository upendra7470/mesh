import os
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from mesh.accounts import Accounts
from mesh.identity import save_identity


def cli(
    home: Path, *args: str, user_input: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "mesh", *args],
        env={**os.environ, "MESH_HOME": str(home)},
        capture_output=True,
        input=user_input,
        check=False,
        text=True,
        timeout=5,
    )


def test_help_and_version(tmp_path: Path) -> None:
    assert "start" in cli(tmp_path, "--help").stdout
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    expected = tomllib.loads(project.read_text(encoding="utf-8"))["project"]["version"]
    assert cli(tmp_path, "--version").stdout.strip() == f"mesh {expected}"


def test_start_preserves_id_across_processes(tmp_path: Path) -> None:
    first = cli(tmp_path, "profile", "--name", "laptop")
    second = cli(tmp_path, "profile", "--name", "desktop")
    assert first.returncode == second.returncode == 0
    assert first.stdout.splitlines()[1] == second.stdout.splitlines()[1]
    assert "Device: desktop" in second.stdout


def test_invalid_name_leaves_no_profile(tmp_path: Path) -> None:
    assert cli(tmp_path, "profile").returncode == 2
    result = cli(tmp_path, "profile", "--name", " ")
    assert result.returncode == 1
    assert "printable name" in result.stderr
    assert not list(tmp_path.iterdir())


def test_storage_error_is_reported(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.touch()
    result = cli(blocked, "profile", "--name", "laptop")
    assert result.returncode == 1
    assert "Could not save" in result.stderr


def test_concurrent_initialization_uses_one_id(tmp_path: Path) -> None:
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(save_identity, tmp_path, f"peer-{i}") for i in range(8)]
        ids = {future.result().id for future in futures}
    assert len(ids) == 1


def test_separate_profiles_have_distinct_ids(tmp_path: Path) -> None:
    first = save_identity(tmp_path / "first", "laptop")
    second = save_identity(tmp_path / "second", "laptop")
    assert first.id != second.id


def test_online_requires_a_tailscale_address(tmp_path: Path) -> None:
    result = cli(tmp_path, "online")
    assert result.returncode == 2
    assert "mesh online --bind" in result.stderr

    result = cli(tmp_path, "online", "192.168.1.20")
    assert result.returncode == 1
    assert "Tailscale IPv4 address" in result.stderr


def test_online_accepts_tailscale_address_before_sign_in(tmp_path: Path) -> None:
    result = cli(tmp_path, "online", "100.64.10.20")
    assert "Username:" in result.stdout


def test_register_and_authenticate_with_one_character_password(tmp_path: Path) -> None:
    result = cli(tmp_path, "register", user_input="alice\nx\nx\n")
    assert result.returncode == 0, result.stderr
    assert Accounts(tmp_path).authenticate("alice", "x") == "alice"


def test_register_rejects_empty_password(tmp_path: Path) -> None:
    result = cli(tmp_path, "register", user_input="alice\n\n\n")
    assert result.returncode == 1
    assert "between 1 and 128 characters" in result.stderr
