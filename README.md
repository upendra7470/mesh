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

### Install from GitHub

Use this one-line command in macOS Terminal, Linux, Windows Command Prompt or PowerShell 7. It installs the current `main` branch. No GitHub account is required.

```sh
uv tool install --reinstall --python 3.12 "mesh-lan @ git+https://github.com/upendra7470/mesh.git@main" && uv tool update-shell
```

Open a **new terminal** and run `mesh --version`. If you use Windows PowerShell 5.1, run the command in Command Prompt instead.

<details>
<summary>Missing uv or Git?</summary>

On Windows, run these commands in Command Prompt, then reopen it.

```cmd
winget install --id astral-sh.uv -e
winget install --id Git.Git -e --source winget
```

On macOS and Linux, follow the [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/) and [Git installation guide](https://git-scm.com/install). Check both with `uv --version` and `git --version`. uv can install Python 3.12 automatically.

</details>

### Other installation options

| Download | How to install |
| --- | --- |
| Python wheel | Type `uv tool install --reinstall --python 3.12 ` followed by the actual path to the downloaded `.whl` file. Run `uv tool update-shell` and reopen your terminal. Git is optional for this installation. |
| Standalone client | When available, download the matching OS and CPU asset from [Releases](https://github.com/upendra7470/mesh/releases). Rename it to `mesh` or `mesh.exe` and place it in a writable directory on your PATH. On macOS or Linux run `chmod +x mesh` in that directory. |

The standalone client needs no Python, Git or uv. Use the GitHub installation above if there is no matching release. A wheel may still need internet access to download dependencies.

### Update an existing installation

```sh
mesh update
```

- **uv tool** — reinstalls from `main` using uv and Git. For a wheel-only setup without Git, reinstall the new wheel using its actual path.
- **Standalone** — checks the latest published stable release and verifies the matching binary's size and SHA-256 digest before replacing it. On Windows, close other Mesh sessions and wait for the PowerShell helper to confirm replacement.
- **Older versions** — if `mesh update` is unavailable, repeat the install command. For older standalone clients that use uv to update, replace the binary manually once.

Check the installed version with `mesh --version`. The version on `main` can differ from the latest stable release.

## Mesh Cloud quick start

Run these commands on both computers. Register once, then use `mesh start` for later chats.

```sh
mesh register
mesh start
```

Choose 12–128 characters for the default relay. Shorter nonblank passwords work locally. The hosted relay is preconfigured for chat across networks. Both people must use the same relay.

### Encrypted inbox preview

Run `mesh register` once, then **`mesh`** in an interactive terminal. Both people
need an upgraded relay and must open their inbox once. Older relays open the live lobby.

| Goal | How |
| --- | --- |
| Invite a friend | `/add chintu` · the other person types `/accept upendra` |
| First conversation | Compare the eight digits independently. Both enter `/verify CODE` only if equal |
| Switch chats | Esc → ↑ or ↓ → Enter · ● online · ○ offline · count = unread |
| Search locally | `/search word` · F1 shows commands |
| Remember a device | `mesh inbox --remember` saves an expiring token in a supported OS keychain |
| End a session | `/logout` revokes it · Ctrl+Q keeps a remembered session |
| Live chat or LAN only | `mesh start` or `mesh start --offline` |
| Link a trusted computer | `mesh link` on the original · `mesh link --join` on a clean device |

**Pending** means saved on this computer. Wait for **stored** before shutting
down if your friend is offline. **Delivered** means their client acknowledged
receipt. Local history stays encrypted. Linked devices can sync up to 30 days
of encrypted records after verifying each contact. The relay purges expired
rows on subsequent writes and allows 20,000 records per sender, including
receipts, media chunks and signalling.

**Device linking.** Sign into the same account on both computers. Use a
separate transfer passphrase and a local QR reader that can enter text into
the hidden prompt. The QR is a reusable encrypted backup. Keep it private.
Revoking a session cannot erase a copied private key.

**Privacy.** The account certificate signs the inbox key. The code is stable
for a pair of identities. Long-lived libsodium boxes do not provide forward
secrecy. The relay sees participants, timing and sizes. Protect local metadata
and key files with OS access controls. Live chat uses fresh session codes.

#### Groups, media and direct connections

- The owner uses `/group lab bob chintu` to set the full member list.
  Repeat with a shorter list to remove someone. Each change starts a new
  membership epoch. `/groups` lists rooms and `/open upendra/lab` opens one.
  All members must verify each other. Up to 12 people share the group via
  individual encrypted messages. Offline members may have stale rosters until
  they sync. Wait for roster changes to reach everyone before sending.
- In a one-to-one inbox use `/record 5` for five seconds of WAV audio
  (1–10 seconds, microphone and PortAudio required), or `/media PATH` for up to
  192,000 bytes. `/preview` shows the latest incoming PNG/JPEG as text or WAV
  duration. `/save NEW_PATH` saves without overwriting.
- Set `MESH_DIRECT=1` on both devices to allow direct text over WebRTC.
  This shares network candidates with verified peers. Without STUN, Mesh uses
  local candidates. For NAT discovery set `MESH_STUN` to a trusted `stun:` URL.
  Direct connectivity depends on network policy. The inbox still uses the
  relay for signalling, synchronization and fallback. Run `mesh start --offline`
  for disconnected networks.

### Connect with a friend in live chat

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

### Send later

In Contacts, type `/queue chintu Hello` for a previously verified contact who is offline.
Mesh saves up to 100 pending texts per contact, encrypted with a key derived from
your local identity. Both people must open the verified chat for delivery.
The CLI and chatbox retry unacknowledged texts on reconnection. **Delivered** means
the receiving app processed the text. Duplicate detection covers the last 4,096
received message IDs. Files and direct offline chats use their existing protocols.
Older clients can chat normally but cannot clear queued messages.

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

The uv installation includes both `mesh` and `mesh-cloud`. Only relay operators need to run `mesh-cloud`.

### Host a relay

The [self-hosting and security guide](docs/cloud.md) covers Docker Compose,
PostgreSQL, HTTPS, and preview limitations. A loopback server is useful for
testing in two terminals. A friend on another network needs the public HTTPS
address of a deployed relay.

## How a connection works

```mermaid
flowchart TD
    A["mesh start"] --> B{"Relay available?"}
    B -->|Yes| C["Online contacts"]
    B -->|No, local login succeeds| D["Nearby discovery"]
    C -->|/nearby| D
    D --> E["LAN first, then Tailscale if available"]
    C --> F["Compare codes and approve"]
    E --> F
    F --> G["Encrypted conversation"]
```

`mesh start --offline` skips both the relay and Tailscale. Direct messages are limited to 4,096 UTF-8 bytes. Live chat history is optional. The inbox stores encrypted records.

## Connection modes

| Situation | Command | Network requirement |
| --- | --- | --- |
| Let Mesh choose | `mesh start` | Hosted relay, local IPv4 LAN or tailnet |
| Discover peers offline | `mesh start --offline` | Same IPv4 LAN with multicast DNS |
| Test in two terminals | `mesh start --local` | Two local usernames on one computer |
| Connect offline by IP | `mesh offline --bind HOST_IP` | Reachable IPv4 address |
| Connect over Tailscale by IP | `mesh online --bind HOST_TAILSCALE_IP` | Shared tailnet with TCP 8765 allowed by default |
| Share a direct invite | `mesh chat --bind HOST_IP` → `mesh join` | Reachable host and a privately shared invite |

For either direct-by-IP mode, run the command printed by the host on the second computer. Use `--port` to override the default port.

**Test offline on two devices.** Install Mesh first. Keep the LAN connected, disconnect its internet uplink, then run `mesh start --offline` on both. Check discovery, messages in both directions, and reconnect after `/quit`.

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

### Experimental LAN handoff

Set `MESH_LAN_HANDOFF=1` on both clients before starting a verified online chat to
share private IPv4 endpoints inside the encrypted session. On the same private
/24 network, Mesh tries sending TLS records directly over UDP. It sends a short
reference through the relay after an authenticated acknowledgement. If the
local route stops responding, the complete record travels through the relay.
Mesh retries the local path after ten seconds. Changing IP requires reconnecting.
The relay still provides ordering and must stay connected. For completely
disconnected networks use `mesh start --offline`.

### Private rooms

Everyone must first verify each other in one-to-one chats. At Contacts, use
`/invite study bob cara` to queue invitations for your next chats with Bob
and Cara. Each person, including the inviter Alice, enters
`/room study alice bob cara`. Everyone sees the roster and joins explicitly.
Rooms use separate pinned TLS links for each pair, require an updated relay,
and support 3–8 simultaneous members. Rooms close when a member leaves.

### Interrupted transfers

Repeat `/file PATH` in the next verified conversation with the same contact.
Updated clients resume at the last authenticated chunk. Mesh keeps one encrypted
partial file per contact and checks the full SHA-256 before allowing `/save PATH`.
Starting a different download replaces that contact's partial file.

### Manage devices

Use encrypted backup and restore to sign in on another computer. Run
`mesh cloud devices` to see login times and reported operating systems.
Use `mesh cloud revoke ID` to sign out one session or `mesh logout` for all.
Revocation ends a login. It cannot erase a copied identity key or prevent
someone who knows the password from signing in again.

### Live conversation commands

In a verified two-person conversation, use `/search TEXT` or `/search` to find
message IDs among the latest 500 texts. Use `/reply ID TEXT`, `/react ID 👍`,
`/edit ID TEXT` or `/delete ID`. Only senders can edit or delete their entries.
Changes update the session search index and appear as notices. They cannot
erase terminal scrollback, saved transcripts or screenshots.

### Chatbox shortcuts

| Key | Action |
| --- | --- |
| F2 | Toggle dark and light themes |
| F3 | Start a search when the input is empty |
| F4 | Toggle private desktop alerts in terminals supporting OSC 9 and focus reporting |
| Ctrl+Q | Leave the conversation |

Alerts are off by default. Set `MESH_NOTIFICATIONS=1` to enable them on launch.
Alerts show only “Mesh: New message” and are limited to one per five seconds.

### Backup relays

Optionally set `MESH_BACKUP_RELAYS` to up to four comma-separated HTTPS origins.
`mesh doctor` probes their readiness. If the main relay is unreachable during
interactive sign-in, Mesh selects the first healthy backup and asks for fresh
credentials. You need an existing account and identity there. It never replicates
accounts, forwards your original credentials or saves an automatic selection.
A mid-chat outage still retries the original relay. Restart to select a backup.

### Experimental two-relay federation

Two independently operated relays can pair. Both administrators set the same
secret `MESH_FEDERATION_KEY` using a random 32-byte URL-safe token, stored
outside Git. Only the second relay sets `MESH_FEDERATION_HUB` to the first
relay's HTTPS origin. Without a key, the endpoint stays disabled.

Each participant signs into their own relay and enters `/cross USERNAME` in
Contacts for the other person. Compare the verification codes independently
before accepting. The partner's identity has a separate pin from a local
contact of the same name. Each server sees routing metadata and certificates.
Passwords and user tokens stay on the home relay. Both users opt in.
For multiple partners set `MESH_FEDERATION_ROUTES` to a JSON object keyed
by a shared lowercase alias. Each entry needs a distinct random `key` as above.
Only the connecting side sets `hub` to its partner's HTTPS origin.
In the live lobby use `/cross bob@campus` for the campus route. Sessions and
contact pins are scoped to that alias. There is no public directory or
cross-relay mailbox replication.

### Package channels

Stable tagged builds prepare an Apple Silicon Homebrew formula, a Windows
x64 portable WinGet manifest and an amd64 Debian package for local APT
installation. These files need release review. Registry publication and a
signed APT repository are separate operator steps. Use the GitHub install
command above until a release is available.

### Release checks and local benchmark

The tag workflow stages a draft with checksums and GitHub build attestations.
Verify a downloaded binary with `gh attestation verify FILE --repo upendra7470/mesh`.
Platform code signing and notarization are separate publisher steps.

Run `uv run --locked pytest -s -q tests/test_cloud.py -k concurrent_relay_load`
to measure ordered bidirectional delivery on loopback. Set `MESH_LOAD_PAIRS`
(1–6) and `MESH_LOAD_ROUNDS` (1–1,000) for larger samples. Timing includes
TLS setup and excludes registration. Traced Python allocations exclude native
library memory. These measurements describe a local test, not hosted capacity.

## Blood migration (experimental)

A staged native-language port is in progress in [`blood/`](blood/).
The experimental native CLI now supports encrypted invite chat, local account
registration, profile storage, and direct IP chat with two-sided verification.
It does not yet support the cloud relay, inbox, discovery, or release packaging.
See the [migration guide](docs/blood-migration.md) for build and test commands.
The Python release remains supported until the native implementation has parity.
