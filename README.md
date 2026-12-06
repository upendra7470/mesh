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

## Chat on Mac and Windows

Install Mesh on both computers and connect them to the same Wi-Fi or wired LAN.
Run this on both:

```sh
mesh start
```

Mesh uses your computer's hostname. To choose a friendlier name, run
`mesh start --name My-Mac`.

1. On either computer, press Enter to refresh the nearby device list if needed.
2. Type the other device's number and press Enter. The other terminal shows an incoming request.
3. Compare the eight-digit verification code shown on both screens or over a trusted call.
   If the codes match, type `y` on both devices to approve.
4. Type a message and press Enter. Use `/quit` to end the chat.

Mesh uses mDNS to find other devices on the LAN. If the list stays empty,
check that both apps are running and that the network allows local discovery
and device-to-device connections. Mesh keeps no chat history.

### Manual connection

If discovery is unavailable, run `mesh chat --bind <your-local-ip>` on the host.
Share the printed invite privately. On the other device, run `mesh join` and
paste the invite. To test on one computer, use `mesh chat` without `--bind`.

Use `mesh profile --name My-Mac` to update the local profile without opening the lobby.

## Development

```sh
uv sync --locked --dev
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv build
```
