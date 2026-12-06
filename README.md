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

## Chat offline on two computers

Install Mesh and Python on both computers before disconnecting. Register a
local account on each using `mesh register`.

1. Connect the computers by Ethernet or to a hotspot that lets clients
   communicate locally. The link needs IPv4 connectivity and can have no
   internet uplink. If an Ethernet link has no assigned addresses, configure
   both interfaces with different addresses on the same subnet, for example
   `192.168.50.1/24` and `192.168.50.2/24`.
2. On the first computer, run `mesh offline` and sign in. It prints the command
   to run on the second computer. To listen on a specific interface, use
   `mesh offline --bind 192.168.50.1` with the first computer's local IP.
3. On the second computer, run the printed command and sign in. For example,
   `mesh offline 192.168.50.1 --port 8765`.
4. Compare the eight-digit verification codes. Type `y` on both ends only
   if they match. Then send messages normally.

Direct mode uses a numeric IPv4 address and does not need DNS, multicast
discovery, or a central server. It uses TLS and exchanges display usernames
after both sides approve. The accounts are local to each computer. If the host
firewall blocks the connection, allow the selected TCP port on the direct
link. For a two-tab test, host with `mesh offline --bind 127.0.0.1`.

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
