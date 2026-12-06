# Mesh

A small terminal app for private, one-to-one chat on a local network. Both
devices connect directly. Sign in with a local account. Chat needs no central server or internet connection once installed.

## Install from the repo

With Python 3.12+ and uv, run this on both devices from the repository directory.

```sh
uv tool install .
```

You can also replace `mesh` with `uv run mesh` when running from the repo.

## Chat in two tabs on the same computer

Create an account for each tab by running `mesh register` twice. For example,
register `alice` and `bob`. Choose a password of at least eight characters.

1. Run `mesh start` in each tab. Sign in with your username and password.
2. In the first tab, press Enter to refresh the list if needed. Type the
   other username's number and press Enter.
3. Compare the eight-digit codes and type `y` in both tabs if they match.
4. Type a message and press Enter. Use `/quit` to close the chat.

Chat requests and received messages show the sender’s username. Received
messages include the local time. Type `/who` for the current chat partner or
`/help` for the command list.

Both tabs use the same local account store. The default lobby listens only
on the computer's loopback interface, so it works without Wi-Fi. Passwords
are stored as salted scrypt hashes. Mesh keeps no chat history.

## Other connection modes

For two computers on the same network, run `mesh start --lan` on each. Register
a local account on each computer first. Usernames and passwords stay on the
computer where they were created.

If LAN discovery is unavailable, the original `mesh chat --bind <your-local-ip>`
and `mesh join` commands still support direct invites.

## Learn from the code

[Read the Mesh learning guide](docs/learning-guide.md) for a file-by-file tour and a walkthrough of one chat message.

## Development

```sh
uv sync --locked --dev
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv build
```
