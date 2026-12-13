# Mesh

**Private, peer-to-peer chat in your terminal.**

Windows · macOS · Linux

[Quick start](#quick-start) · [Cloud quick start](#mesh-cloud-quick-start) · [Connection modes](#connection-modes) · [Live test results](#verified-compatibility) · [Learning guide](docs/learning-guide.md)

```text
$ mesh start

Online Mesh users
  1. chintu

Connected. Chatting with chintu.
[18:24] chintu: Hello from the other side.
```

## Quick start

### 1. Install the prerequisites

Mesh requires Python 3.12 or later. uv can install Python when needed. To install Mesh from the public repository, you'll also need Git. No GitHub account is required.

**Windows (Command Prompt or PowerShell)**

```cmd
winget install --id astral-sh.uv -e
winget install --id Git.Git -e --source winget
```

Skip any tool you already have. Close the terminal and open a new one after installation. Verify with `uv --version` and `git --version`. If WinGet is unavailable, use the official [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/) and [Git for Windows installer](https://git-scm.com/download/win).

**macOS and Linux:** Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Git](https://git-scm.com/install) if they are missing.

### 2. Install or update Mesh

```sh
uv tool install --reinstall --python 3.12 "mesh-lan @ git+https://github.com/upendra7470/mesh.git@main"
uv tool update-shell
```

Open a new terminal and run `mesh --version`.

If you received a wheel instead, run `uv tool install --reinstall ./mesh_lan-1.0.0rc1-py3-none-any.whl` from the download folder, using the actual filename. Wheel installation does not require Git. Dependency downloads may need internet access.

### 3. Start a chat

**On both computers**

1. Run `mesh register` once. Choose 12–128 characters for the default relay. Shorter nonblank passwords work locally.
2. Run `mesh start`, sign in, and pick the other username. Press Enter to refresh the list.
3. Compare the eight-digit codes through a trusted channel. If they match, both type `y` and chat.

| Verify install | Chat commands |
| --- | --- |
| `mesh --version` | `/who` shows the peer · `/help` lists commands · `/quit` disconnects |

If the shell cannot find `mesh`, run `uv tool update-shell` and open a new terminal.

## Mesh Cloud quick start

Use this mode for chat across networks without Tailscale. Both people need the
same publicly reachable **HTTPS Mesh Cloud relay**. The default relay is hosted on Render. An alternative relay can be configured
using mesh cloud config. Use the same
`mesh register` and `mesh start` commands for nearby and online chat.

### Install the cloud client on both computers

```sh
uv tool install --reinstall --python 3.12 "mesh-lan @ git+https://github.com/upendra7470/mesh.git@main"
uv tool update-shell
```

Open a new terminal and create your account. The default relay requires a password of 12–128 characters.

```sh
mesh register
```

### Connect with a friend

1. Both run `mesh start` and sign in. Mesh links the account to the configured relay on first sign-in.
2. Type your friend's username to send a request. Your friend selects your name
   to accept. The contact list shows when accepted contacts are online.
3. Both select each other. Mesh displays a fresh eight-digit code on both screens.
   Compare the codes and both type `y` if they match.
4. Type your messages and use `/quit` to return to the contact list.

Mesh looks for nearby users if the relay is unavailable and your credentials work
on this device. Type `/nearby` in the contacts screen to switch to nearby chat.
An existing relay username with a different password is kept separate. If a
temporary relay address stops working, `mesh start` lets you enter the current
address from your host. Check the new address before entering your password again.
Mesh saves it only after sign-in and identity verification.

### Chat and file shortcuts

| Action | Command |
| --- | --- |
| Use only nearby routes, without relay or Tailscale discovery | `mesh start --offline` |
| Open a chatbox from the contact list | `/box USERNAME` |
| Send a small attachment in either online view | `/send PATH` |
| Transfer a file up to 64 MiB | `/file PATH` |
| Save the most recent file to a new path | `/save PATH` |

After a network interruption, compare the fresh code on both screens. Resend any interrupted transfer.
Online sessions expire after 15 minutes of inactivity or 12 hours total. Certificates renew automatically on sign-in with the same identity key.

### Account setup and recovery

- If the relay requires a longer password, `mesh start` offers to upgrade it for both local and online sign-in. Press Enter to keep the local password and continue nearby.
- After your first online sign-in, run `mesh cloud backup identity.mesh`. Choose a separate backup passphrase of 12–128 characters. Keep the encrypted file somewhere safe off the device.
- On a clean device using the same relay, run `mesh cloud restore identity.mesh`. Enter your account password and backup passphrase, then run `mesh start`. Verify contacts again. If a device was lost, use `mesh logout` to revoke online sessions.

Recovery requires a backup made before losing the original device. It restores the identity key only. It does not restore chat history, saved contact fingerprints or a forgotten password. A stolen private key still requires separate remediation.

Both `mesh` and `mesh-cloud` are installed by default. Only relay operators need to run `mesh-cloud`.

### Host a relay

The [self-hosting and security guide](docs/cloud.md) covers Docker Compose,
PostgreSQL, HTTPS, and preview limitations. A loopback server is useful for
testing in two terminals. A friend on another network needs the public HTTPS
address of a deployed relay.

## How a connection works

```mermaid
flowchart TD
    A["Sign in and select a peer"] --> B{"Available route"}
    B -->|"Preferred"| C["Local IPv4 LAN"]
    B -->|"Across networks"| D["Tailscale"]
    C -->|"LAN connection fails"| D
    C --> E["Compare verification codes"]
    D --> E
    E --> F["Approve and exchange TLS-encrypted messages"]
```

Mesh discovers users through multicast DNS on the LAN and the Tailscale client across networks. Alternate routes are grouped by TLS certificate. Route fallback happens before pairing. Start a new chat if an active connection drops.

| Privacy | Scope |
| --- | --- |
| TLS between Mesh processes · Local accounts with salted scrypt password hashes · No saved chat history | One-to-one · One line per message · Up to 4,096 bytes per message |

Mesh requires no messaging server. A Tailscale route can carry encrypted traffic through a relay.

## Connection modes

| Situation | Command | Network requirement |
| --- | --- | --- |
| Let Mesh choose | `mesh start` | Shared IPv4 LAN or tailnet |
| Discover peers offline | `mesh start --lan` | Same IPv4 LAN with multicast DNS |
| Test in two terminals | `mesh start --local` | Two local usernames on one computer |
| Connect offline by IP | `mesh offline --bind HOST_IP` | Reachable IPv4 address |
| Connect over Tailscale by IP | `mesh online --bind HOST_TAILSCALE_IP` | Shared tailnet with TCP 8765 allowed by default |
| Share a direct invite | `mesh chat --bind HOST_IP` → `mesh join` | Reachable host and a privately shared invite |

For either direct-by-IP mode, run the command printed by the host on the second computer. Use `--port` to override the default port.

**Test offline on two devices.** Install Mesh first. Keep the LAN connected, disconnect its internet uplink, switch off Tailscale, then run `mesh start --lan` on both. Check discovery, messages in both directions, and reconnect after `/quit`.

## Verified compatibility

All six pairings passed in the [live Tailscale test run](https://github.com/upendra7470/mesh/actions/runs/47684638062), using independent GitHub-hosted runners.

| Peer A ↓ / Peer B → | Windows | macOS | Ubuntu |
| --- | :---: | :---: | :---: |
| **Windows** | ✓ | ✓ | ✓ |
| **macOS** | ✓ | ✓ | ✓ |
| **Ubuntu** | ✓ | ✓ | ✓ |

The live suite checks both hosting directions, code matching, reconnect, and ordered concurrent delivery with English, Telugu, emoji, punctuation, and 4,096-byte messages. The offline LAN procedure exercises a separate path.

## Development

```sh
uv sync --locked --dev
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv build
```

Run the source checkout with `uv run mesh`. Follow a message through the code in the [learning guide](docs/learning-guide.md).

<details>
<summary>Live integration and smoke tests</summary>

The [full platform workflow](.github/workflows/full-platform-test.yml) supports one pairing or all six. Configure `TAILSCALE_AUTHKEY` with an ephemeral, pre-authorized, reusable key. Allow TCP **8765** for chat and **8766** for test coordination. macOS runners use the headless Tailscale daemon with peer-scoped PF rules.

```sh
gh workflow run full-platform-test.yml --repo upendra7470/mesh --ref main -f combination=windows-macos
gh workflow run full-platform-test.yml --repo upendra7470/mesh --ref main -f combination=all
```

| Test | How to run |
| --- | --- |
| Dedicated Windows ↔ Ubuntu | Dispatch the [two-runner workflow](.github/workflows/cross-platform-test.yml) |
| Manual Windows or Linux smoke test | Dispatch the [Windows workflow](.github/workflows/windows-test.yml) or [Linux workflow](.github/workflows/linux-test.yml). Set `peer_ip`, compare codes, and complete the printed challenge. Set `minimum_sessions` to 2 to check reconnect |
| Local smoke listener | `uv run python scripts/linux_chat.py --bind 127.0.0.1 --port 0 --seconds 60 --approve-test` |

If discovery fails, check key enrollment and peer visibility. For timeouts, check TCP 8766 for coordination and 8765 for chat. Retry all jobs together so both peers share the attempt ID.

</details>

## License

[MIT](LICENSE)
