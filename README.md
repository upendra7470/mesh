# Mesh

**Private, peer-to-peer chat from your terminal.** Mesh discovers people on your local network and can reach them across networks through Tailscale. It runs on Windows, macOS, and Linux and requires no Mesh messaging server.

[Standard CI](https://github.com/upendra7470/mesh/actions/workflows/ci.yml) · [Live compatibility results](https://github.com/upendra7470/mesh/actions/runs/47684638062) · [Learning guide](docs/learning-guide.md)

## Install

Mesh requires Python 3.12 or later and [uv](https://docs.astral.sh/uv/).

**From this private repository**, with GitHub access configured:

```sh
uv tool install --reinstall "git+https://github.com/upendra7470/mesh.git@main"
```

**From a wheel**, run the following from the download folder. Replace the filename if your build has a different version. Wheel installation requires no GitHub account. Internet access may be needed to fetch dependencies.

```sh
uv tool install --reinstall ./mesh_lan-0.9.0-py3-none-any.whl
```

Run `mesh --version` to verify the install. If your terminal cannot find `mesh`, run `uv tool update-shell` and open a new terminal.

## Start a chat

1. Run `mesh register` once on each computer. Choose a username and a password of at least eight characters.
2. Run `mesh start` on both computers and sign in. Select the other user's number. Press Enter to refresh the list if they just signed in.
3. Compare the eight-digit verification codes through a trusted channel. If they match, type `y` on both ends, then send a message.

During a chat, use `/who` to see the connected user, `/help` to list commands, or `/quit` to disconnect.

## Connection modes

| Use case | Command | Requirements |
| --- | --- | --- |
| Automatic discovery and route selection | `mesh start` | A shared IPv4 LAN, a shared Tailscale network, or both |
| Offline LAN discovery | `mesh start --lan` | Same IPv4 LAN with device-to-device traffic and multicast DNS allowed |
| Two terminals on one computer | `mesh start --local` | Separate usernames in the shared local account store |
| Offline chat by IP | `mesh offline --bind HOST_IP` | An IPv4 link between devices. Run the printed command on the second device |
| Tailscale chat by IP | `mesh online --bind HOST_TAILSCALE_IP` | Both devices on the same tailnet. Run the printed command on the second device |
| Direct connection by invite | `mesh chat --bind HOST_IP`, then `mesh join` | A reachable host address and a privately shared invite |

For an offline LAN test, install Mesh first. Keep both devices connected to the LAN, disconnect its internet uplink, and turn off Tailscale. Run `mesh start --lan` on both devices and verify discovery, message delivery in both directions, and a fresh connection after `/quit`. When multicast discovery is unavailable, use the direct offline command. Its default TCP port is 8765.

For chat across networks, the tailnet policy and the host firewall must allow TCP 8765. The selected port can be changed in direct modes with `--port`.

## How Mesh works

Mesh discovers peers through multicast DNS on an IPv4 LAN and through the installed Tailscale client across networks. It groups endpoints that share a TLS certificate, prefers a LAN route, and can try a Tailscale route if the LAN connection fails to open or verify. Start a new chat if an established session drops.

Messages travel over TLS between the two Mesh processes. Tailscale can relay encrypted traffic when a direct network path is unavailable. Passwords stay on the device as salted scrypt hashes, display names are local, and Mesh keeps no chat history. Chats are one-to-one and line-oriented, with a 4,096-byte limit per message.

## Verified compatibility

The [full live integration run](https://github.com/upendra7470/mesh/actions/runs/47684638062) passed all six Tailscale pairings on independent GitHub-hosted runners.

| Peer A | Peer B | Result |
| --- | --- | --- |
| Windows | Windows | Pass |
| Ubuntu | Ubuntu | Pass |
| macOS | macOS | Pass |
| Windows | Ubuntu | Pass |
| Windows | macOS | Pass |
| Ubuntu | macOS | Pass |

Each pair checked verification-code matching, both hosting directions, reconnect, and ordered concurrent delivery of English, Telugu, emoji, punctuation, and 4,096-byte messages. The offline LAN test above checks discovery on a real local network separately.

## Development and testing

```sh
uv sync --locked --dev
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv build
```

Use `uv run mesh` to run the source checkout. See the [learning guide](docs/learning-guide.md) for a walkthrough from sign-in to message delivery.

### Live runner tests

The [full platform workflow](.github/workflows/full-platform-test.yml) runs one selected pairing or all six. It requires the repository secret `TAILSCALE_AUTHKEY` with an ephemeral, pre-authorized, reusable key. The test devices need tailnet access to TCP 8765 for Mesh and TCP 8766 for coordination. macOS runners use the headless Tailscale daemon and peer-scoped PF rules.

```sh
gh workflow run full-platform-test.yml --repo upendra7470/mesh --ref main -f combination=windows-macos
gh workflow run full-platform-test.yml --repo upendra7470/mesh --ref main -f combination=all
```

The earlier [Windows–Ubuntu workflow](.github/workflows/cross-platform-test.yml) and manual [Windows](.github/workflows/windows-test.yml) and [Linux](.github/workflows/linux-test.yml) smoke tests remain available. For a manual smoke test, set `peer_ip` to your test computer's Tailscale IPv4 address, compare its verification code with the runner's, and complete the printed challenge. Set `minimum_sessions` to 2 to check reconnection. A disposable local listener is also available:

```sh
uv run python scripts/linux_chat.py --bind 127.0.0.1 --port 0 --seconds 60 --approve-test
```

For runner failures, check key enrollment and peer visibility first, then TCP 8766 for coordination and TCP 8765 for chat. Retry all jobs together so both peers use the same attempt ID.

## License

[MIT](LICENSE)
