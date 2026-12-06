"""Plan the live runner matrix and collate its per-peer result artifacts."""

import argparse
import json
import os
import re
import subprocess
from itertools import combinations_with_replacement
from pathlib import Path

PLATFORMS = {
    "windows": "windows-latest",
    "linux": "ubuntu-latest",
    "macos": "macos-15",
}
PAIRS = tuple("-".join(pair) for pair in combinations_with_replacement(PLATFORMS, 2))


def selected_pairs(selection: str) -> tuple[str, ...]:
    if selection == "all":
        return PAIRS
    if selection not in PAIRS:
        raise ValueError(f"Unsupported platform combination: {selection}")
    return (selection,)


def plan(selection: str) -> list[dict[str, str]]:
    workers = []
    for pair in selected_pairs(selection):
        first, second = pair.split("-")
        for role, platform in (("a", first), ("b", second)):
            workers.append(
                {
                    "pair": pair,
                    "role": role,
                    "platform": platform,
                    "runner": PLATFORMS[platform],
                }
            )
    return workers


def route_type(output: str) -> str:
    for line in output.splitlines():
        if line.startswith("pong from ") and " via " in line:
            path = line.split(" via ", 1)[1].split(" in ", 1)[0]
            if path.startswith("DERP("):
                return "DERP"
            if re.fullmatch(r"(?:[\d.]+|\[[\da-fA-F:]+\]):\d+", path):
                return "direct"
    return "unobserved"


def sample_route() -> None:
    env = os.environ
    route = "unobserved"
    peer = env.get("MESH_PEER")
    if peer:
        try:
            result = subprocess.run(
                [env["MESH_TS"], "ping", "--until-direct=false", "--c=1", peer],
                check=True,
                capture_output=True,
                text=True,
                timeout=8,
            )
            route = route_type(result.stdout)
        except (subprocess.SubprocessError, OSError):
            # An informational route sample can be unavailable after chat closes.
            pass
    Path("mesh-route.txt").write_text(route, encoding="utf-8")


def save_result() -> None:
    env = os.environ
    sample = Path("mesh-route.txt")
    route = sample.read_text(encoding="utf-8") if sample.is_file() else "unobserved"
    steps = {
        key.lower(): env.get(key, "not run") or "not run"
        for key in ("DISCOVERY", "MESSAGING", "CLEANUP")
    }
    passed = all(value == "success" for value in steps.values())
    data = {**steps, "route": route, "passed": passed}
    Path("mesh-platform-result.json").write_text(json.dumps(data), encoding="utf-8")
    with Path(env["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
        summary.write(
            f"\nDiscovery: **{steps['discovery']}** · Route sample: **{route}** · "
            f"Cleanup: **{steps['cleanup']}** · Overall: **{'PASS' if passed else 'FAIL'}**\n"
        )


def summarize(selection: str, directory: Path) -> bool:
    attempt = os.getenv("GITHUB_RUN_ATTEMPT", "1")
    all_passed = True
    rows = ["| Combination | Peer A | Peer B | Result |", "| --- | --- | --- | --- |"]
    for pair in selected_pairs(selection):
        cells = []
        passes = []
        for role in ("a", "b"):
            path = (
                directory
                / f"mesh-result-{attempt}-{pair}-{role}"
                / "mesh-platform-result.json"
            )
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                good = data["passed"] is True
                cells.append(f"{'PASS' if good else 'FAIL'} ({data['route']})")
            else:
                good = False
                cells.append("Missing")
            passes.append(good)
        passed = all(passes)
        all_passed = all_passed and passed
        rows.append(
            f"| {pair} | {cells[0]} | {cells[1]} | {'PASS' if passed else 'FAIL'} |"
        )
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
        summary.write("## Mesh live compatibility matrix\n\n" + "\n".join(rows) + "\n")
    return all_passed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "route", "result", "summary"))
    parser.add_argument("selection", nargs="?", default="all")
    args = parser.parse_args()
    if args.command == "plan":
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            output.write(
                "matrix=" + json.dumps({"include": plan(args.selection)}) + "\n"
            )
    elif args.command == "route":
        sample_route()
    elif args.command == "result":
        save_result()
    else:
        return 0 if summarize(args.selection, Path("mesh-results")) else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
