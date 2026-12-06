# Mesh

Mesh is a Python project for direct messaging between devices on a local network.
Phase 1 implements the local device profile. Running `mesh start` creates or updates
that profile and exits. It opens no network connections.

## Quick start

Install Python 3.12 or later and uv, then run from the repository root.

```sh
uv sync --dev
uv run mesh --help
uv run mesh start --name laptop
uv run mesh start --name my-laptop
```

Both start commands print the same peer ID. The random UUID identifies a local
profile. Cryptographic identity and fingerprint verification are planned for pairing.

Mesh stores the profile in `~/Library/Application Support/Mesh` on macOS,
`%LOCALAPPDATA%\Mesh` on Windows, and `${XDG_CONFIG_HOME:-~/.config}/mesh` on
Linux. Set the `MESH_HOME` environment variable to use another directory.
Exit codes are 0 on success, 1 for profile errors, and 2 for command usage errors.

## Development

```sh
uv sync --dev
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv build
```

## Roadmap

Phase 2 adds bounded TCP frames and direct loopback messaging. Later phases add
acknowledgments, LAN discovery, fingerprint pairing, pinned TLS, interactive chat,
optional history, and group messaging.
