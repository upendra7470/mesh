# Mesh

A small terminal app for private, one-to-one chat on a local network. Both
devices connect directly. Sign in with a local account. Chat needs no central server or internet connection once installed.

## Install or update Mesh

With Git authenticated to this private repository and uv installed, run this
from any folder on either computer:

```sh
uv tool install --reinstall "git+https://github.com/upendra7470/mesh.git@main"
```

Run `mesh --version` to check the install. If `mesh` is missing from your
terminal, run `uv tool update-shell` and open a fresh terminal. If you're
developing Mesh, you can run it from the repository with `uv run mesh`.

## Chat with `mesh start`

1. On each computer, run `mesh register` once. Enter a username, password, and
   password confirmation. Existing Mesh accounts work too.
2. Run `mesh start` on both computers and sign in. Mesh shows users it can
   reach on the local network or through Tailscale. Press Enter to refresh
   when someone starts after you.
3. Either person can choose the other username by number. Compare the
   eight-digit codes and type `y` on both sides if they match. Then chat.

### How Mesh chooses a connection

- **Local:** Mesh discovers users on the same IPv4 LAN. Local chat works
  without internet when the network permits device-to-device traffic and
  multicast discovery.
- **Across networks:** Connect both computers to the same Tailscale network.
  Mesh uses the local Tailscale client to locate users and reach them over
  the internet. An internet route has no Wi-Fi radio-distance limit.
- **When both routes exist:** Mesh groups routes by the same TLS certificate,
  tries the LAN before the internet, and tries the alternate route when the
  first connection fails to open or verify. An interrupted chat needs to
  be started again.

Chat runs over TLS between the two Mesh processes, after the two people
compare and approve the session code. Mesh runs no messaging server.
Tailscale handles network coordination and can relay encrypted traffic for
internet mode. Accounts are local and display names are not global identities.

For internet discovery, the network policy and device firewall must allow
TCP port 8765 between the Tailscale devices. For two tabs on one computer,
use `mesh start --local` in both.

## Chat in two tabs on the same computer

Create an account for each tab by running `mesh register` twice. For example,
register `alice` and `bob`. Choose a password of at least eight characters.

1. Run `mesh start --local` in each tab. Sign in with your username and password.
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

### Manual Tailscale smoke tests

Dispatch **Mesh Windows Test** or **Mesh Linux Test** from GitHub Actions. Set
`peer_ip` to your test computer's Tailscale IPv4 address. The runner uses the
repository's `TAILSCALE_AUTHKEY` secret. Use a short-lived, ephemeral key for
disposable runners and allow TCP 8765 between the test devices.

When the job prints its Mesh command, run it on your test computer and sign in.
Compare your verification code with the workflow log before entering `y`.
The disposable runner approves only its side. In Mesh, send the exact
`reply ...` message requested by the runner and look for **Mesh round-trip
verified.** A run with no verified sessions fails even if the listener was
reachable. Set `minimum_sessions` to 2 and use `/quit` between exchanges to
check reconnection.

Both scripts also support a disposable loopback run. From the repository, use
`uv run python scripts/linux_chat.py --bind 127.0.0.1 --port 0 --seconds 60 --approve-test`.
The listener prints a command for your second terminal.

### Automated Windows ↔ Ubuntu runner test

After the workflow is present on the default branch, open **Actions → Mesh
Cross-Platform Messaging Test → Run workflow**, select the branch to test, and
click **Run workflow**. With an authenticated GitHub CLI, the equivalent is:

```sh
gh workflow run cross-platform-test.yml --repo upendra7470/mesh --ref main
```

Set the existing repository secret `TAILSCALE_AUTHKEY` to a key that can enroll
both runners in the same tailnet. Use an ephemeral, pre-authorized, reusable
key scoped to test devices. The tailnet policy must allow the two test devices
to connect on TCP 8765 (Mesh) and 8766 (coordination). No personal device needs
to be online.

Both matrix jobs start independently. They find each other by exact names
derived from the run ID and attempt in the authenticated Tailscale peer list.
Ubuntu opens a separate control stream to Windows over Tailscale. A bounded
readiness handshake starts each Mesh session, and the jobs authenticate the control
stream with challenge-response using the existing secret before comparing
their TLS verification codes. Only the disposable test harness
types `y`, after the codes match. Mesh still uses its normal sign-in, approval,
and encrypted chat. Either direct or DERP connectivity can carry the traffic.

Windows hosts twice to exercise reconnect, then Ubuntu hosts. Each side
concurrently sends a unique challenge and a batch covering English, Telugu,
emoji, punctuation, and a 4,096-byte message. Both sides check exact content
and ordering, acknowledge the challenge, and verify that no extra messages
arrive before shutdown.

Open the job summaries for authentication, code comparison, message counts,
integrity, reconnect, duration, and cleanup. A runner passes only after all
three sessions and its cleanup succeed. Sanitized diagnostics are attached
when generated. A discovery timeout usually means a key, device approval, or
peer-visibility problem. A control timeout points to TCP 8766 or tailnet
policy. A Mesh readiness or exchange failure points to TCP 8765, pairing, or
the CLI. Re-run **all jobs**, since both runner names use the same attempt ID.

### Full live platform matrix

Mesh supports Windows, Ubuntu Linux, and macOS. Standard CI runs on all three.
The **Mesh Full Platform Messaging Test** workflow is a separate, opt-in test
with two GitHub-hosted runners per selected combination.

| Combination | Live evidence |
| --- | --- |
| Windows ↔ Windows | Unified workflow run pending |
| Linux ↔ Linux | Unified workflow run pending |
| macOS ↔ macOS | Unified workflow run pending |
| Windows ↔ Linux | Previous [two-runner workflow passed](https://github.com/upendra7470/mesh/actions/runs/47682365150). Unified workflow run pending |
| Windows ↔ macOS | Unified workflow run pending |
| Linux ↔ macOS | Unified workflow run pending |

Once the workflow is registered on the default branch, select **Actions →
Mesh Full Platform Messaging Test → Run workflow**. Choose one combination or
`all`. For example:

```sh
gh workflow run full-platform-test.yml --repo upendra7470/mesh --ref main -f combination=windows-macos
gh workflow run full-platform-test.yml --repo upendra7470/mesh --ref main -f combination=all
```

The workflow uses the existing `TAILSCALE_AUTHKEY`. Use an ephemeral,
pre-authorized, reusable key for disposable test devices. Tailnet policy must
permit TCP 8765 and 8766 between the test devices. Names include the run ID,
attempt, pair, and role, so even two runners on the same OS can discover each
other. Each runner binds to its own Tailscale address and limits inbound test
traffic to its peer. Both direct and DERP can carry the test traffic. The
reported route is a sample after messaging, since Tailscale can switch paths.

macOS uses Homebrew's headless `tailscaled` and its native system daemon. The
runner must permit creation of the native utun interface and scoped PF rules.
A failure at those steps is a runner setup failure. If the hosted image cannot
support the headless daemon or PF, use two dedicated macOS runners with that
configuration validated and revisit the harness's hosted-runner approval
guard before enabling unattended pairing there.

Each pair uses two messaging jobs plus a shared planner and summary. The full
suite schedules 12 messaging jobs, four per OS. Queue limits can affect
readiness, so run an individual pair if both jobs cannot start within the
discovery window. Inspect the compatibility matrix and each runner's summary
for the message checks and cleanup. Re-run all jobs together if retrying.
Mesh is line-oriented, so the test sends ordered lines of a multiline example
as separate messages.
