import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "platform_matrix.py"


def invoke(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    binary = os.environ.get("MESH_MATRIX_BINARY")
    command = [binary] if binary else [sys.executable, str(SCRIPT)]
    return subprocess.run(
        [*command, *args],
        cwd=tmp_path,
        env={
            **os.environ,
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_OUTPUT": str(tmp_path / "output"),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        },
        text=True,
        capture_output=True,
        timeout=5,
        check=False,
    )


@pytest.mark.parametrize("selection", ["all", "macos-macos", "windows-linux"])
def test_planner_provisions_two_roles_per_pair(tmp_path: Path, selection: str) -> None:
    result = invoke(tmp_path, "plan", selection)
    assert result.returncode == 0, result.stderr
    output = (tmp_path / "output").read_text().removeprefix("matrix=")
    matrix = json.loads(output)["include"]
    mapping = {}
    for entry in matrix:
        mapping.setdefault(entry["pair"], set()).add(entry["role"])
    expected = {
        "windows-windows",
        "windows-linux",
        "windows-macos",
        "linux-linux",
        "linux-macos",
        "macos-macos",
    }
    assert set(mapping) == (expected if selection == "all" else {selection})
    assert len(matrix) == len(mapping) * 2
    assert all(roles == {"a", "b"} for roles in mapping.values())
    assert all(entry["runner"] for entry in matrix)


def test_summary_fails_when_a_peer_is_missing(tmp_path: Path) -> None:
    result_dir = tmp_path / "mesh-results" / "mesh-result-1-macos-macos-a"
    result_dir.mkdir(parents=True)
    (result_dir / "mesh-platform-result.json").write_text(
        json.dumps({"passed": True, "route": "DERP"})
    )
    result = invoke(tmp_path, "summary", "macos-macos")
    assert result.returncode == 1
    assert (
        "| macos-macos | PASS (DERP) | Missing | FAIL |"
        in (tmp_path / "summary").read_text()
    )


def test_summary_requires_both_successful_workers(tmp_path: Path) -> None:
    for role, route in (("a", "direct"), ("b", "DERP")):
        result_dir = tmp_path / "mesh-results" / f"mesh-result-1-linux-macos-{role}"
        result_dir.mkdir(parents=True)
        (result_dir / "mesh-platform-result.json").write_text(
            json.dumps({"passed": True, "route": route})
        )
    result = invoke(tmp_path, "summary", "linux-macos")
    assert result.returncode == 0
    assert (
        "| linux-macos | PASS (direct) | PASS (DERP) | PASS |"
        in (tmp_path / "summary").read_text()
    )
