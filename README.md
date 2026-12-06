# Mesh

A small terminal app for private, one-to-one chat on a local network. Both
devices connect directly. Mesh needs no accounts, server, or internet connection
to chat once installed.

## Install from the repo

With Python 3.12+ and uv, run this on both devices from the repository directory.

```sh
uv tool install .
```

You can also replace `mesh` with `uv run mesh` when running from the repo.

## Chat in two terminals

1. In the first terminal, run `mesh chat`. Copy the value after `Invite:`.
2. In the second terminal, run `mesh join` and paste that invite at the prompt.
3. Type a message and press Enter. Type `/quit` to close the chat.

## Chat on two devices

Connect both devices to the same Wi-Fi network. On the host, replace the
example address with the host's local IPv4 address.

```sh
mesh chat --bind 192.168.1.42
```

Share the invite privately. The other device runs `mesh join` and pastes it.
Some guest networks block device-to-device connections. If the host firewall
blocks the connection, use `--port 8765` and allow that port on the local network.

Each invitation contains the host's TLS certificate fingerprint and a random
secret. The invite admits one peer. Anyone who gets the invite can use it,
so share it over a trusted channel. Mesh uses TLS 1.3 and keeps no chat history.

The original local profile command, `mesh start --name laptop`, remains available
and is optional.

## Development

```sh
uv sync --locked --dev
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv build
```
