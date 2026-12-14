# Mesh Cloud preview

Mesh Cloud adds an optional internet relay to Mesh. Two people can connect to
the same deployment over the internet without installing Tailscale, discovering
IP addresses, or forwarding ports on their own routers. The default HTTPS relay is preconfigured. Deploy a separate server only for self-hosting. Existing LAN and Tailscale commands remain available.

```mermaid
flowchart LR
    A["Alice's Mesh CLI"] -->|"WSS carrying peer TLS records"| C["Mesh Cloud"]
    B["Bob's Mesh CLI"] -->|"WSS carrying peer TLS records"| C
    C --> D["PostgreSQL or local SQLite"]
    C --- E["Accounts · approved contacts · temporary sessions"]
```

## Local development

From the repository checkout, start the relay on loopback.

```sh
uv sync --locked --dev
uv run mesh-cloud
```

It starts on port 8765 with SQLite. In separate terminals, run the same
commands below for both users. For a real internet test, replace the loopback
origin with the shared server's HTTPS origin.

```sh
uv run mesh cloud config http://127.0.0.1:8765
uv run mesh register
```

1. Both run `uv run mesh start` and sign in.
2. Alice types Bob's username. Bob selects Alice's incoming request.
3. Both select each other. Compare the eight-digit code and type `y` if it
   matches. Verify the code with the person you intended to reach, for example
   by reading it aloud on a call. The code changes for each connection.
4. Chat and type `/quit` to return to the contact list.

Accepted contacts show when a contact is signed in and active in Mesh.
To cancel a request or remove a contact, use `mesh cloud remove USER`.
Use `mesh cloud block USER` and `mesh cloud unblock USER` to control access.

Install both commands from a checkout with `uv tool install .`. The legacy extras remain supported.

## Choose a cloud password minimum

The relay defaults to 12 characters for new accounts. Set
`MESH_CLOUD_MIN_PASSWORD_LENGTH` to an integer from 1 to 128 on your relay
to use a different minimum. Existing accounts can still sign in.

| Relay setup | Allow passwords as short as one character |
| --- | --- |
| macOS or Linux terminal | Start the relay with `MESH_CLOUD_MIN_PASSWORD_LENGTH=1 uv run mesh-cloud`. |
| Docker Compose | Add `MESH_CLOUD_MIN_PASSWORD_LENGTH=1` to `.env` and run `docker compose up --build -d mesh`. |

Update the client and run `mesh register` to choose and confirm your password.

## Self-host with Docker Compose

1. Copy `.env.example` to `.env` and set a random hexadecimal database
   password. Keep this file private. For example, generate the value with
   `openssl rand -hex 32`.
2. Run `docker compose up --build -d`. Check
   `curl --fail http://127.0.0.1:8765/ready`. PostgreSQL data lives in the
   named Compose volume.
3. Point a DNS name at the host and expose the relay with a TLS-terminating
   proxy. The Compose port is bound to loopback. For a Caddy proxy running
   on the same host, the following is the shape of the configuration:

```caddyfile
mesh.example.com {
    request_body {
        max_size 8KB
    }
    reverse_proxy 127.0.0.1:8765
}
```

Replace the example domain. Keep access logging disabled or redact headers. If the proxy connects from a
different address, set `MESH_CLOUD_TRUSTED_PROXIES` to its exact address.
Keep the backend behind the proxy so the rate limiter can trust the forwarded
client address.
Use a proxy that forwards WebSocket upgrades. Keep one relay worker since
the active WebSocket registry lives in process memory. For hosted container
platforms, set `MESH_CLOUD_DATABASE` to a SQLAlchemy PostgreSQL connection
URL and bind `MESH_CLOUD_BIND=0.0.0.0` and `MESH_CLOUD_PORT` to the platform's
assigned port. Check the platform's WebSocket support and idle limits.

![Mesh Cloud terminal chat preview](assets/mesh-cloud-chat.svg)

## Protocol and trust

- Passwords are Argon2id hashes. Random bearer tokens expire after 15 minutes of inactivity,
  are stored only as hashes server-side, and can be revoked on logout.
  Credentials and tokens go only to the configured origin. HTTP and
  WebSocket client redirects are rejected.
- The server manages names, approvals, and routing. It knows who is talking
  and when, and sees traffic sizes, but honest clients exchange standard
  TLS 1.3 records inside the relay. Both endpoints verify the exact peer
  certificate. The guided lobby asks users to compare a code derived from the
  TLS connection before saving the peer certificate fingerprint. Previously
  saved fingerprints still protect against unexpected identity changes.
- Local private keys are files under the user's Mesh directory. This preview
  relies on local filesystem access controls. It has no OS keychain integration
  or automatic key rotation. Use [encrypted identity backups](../README.md#account-setup-and-recovery) to move devices. On sign-in, Mesh renews certificates with 30 days or less remaining,
  including expired certificates. The client signs the replacement with the original key.
  The relay and peers validate that key before accepting the new certificate.
  The original fingerprint and encrypted backups remain valid. Update both clients
  and the relay before renewal. Store backups safely. A compromised endpoint or a peer who accepts
  a code without comparing it with the intended peer is outside the threat model.
- Messages are ordered within one TLS session. The inner stream uses a 4-byte
  big-endian length and 1–4,096 UTF-8 bytes per message. A leading escape byte protects literal file-control prefixes. Update both peers for this feature. The relay is live-only
  and holds bounded buffers in memory. It does not persist or read chat text.

## Session and transfer behavior

- Sessions expire after 15 idle minutes or 12 hours total. Automatic contact polling and idle socket checks do not extend the session. Sign in again after expiry.
- On first deployment the relay adds a session deadline and expires old tokens. Existing accounts and contacts remain intact.
- The single-worker relay caches permission decisions for up to one second per connection. Logout, session revocation and contact changes invalidate them immediately.
- When the connection drops unexpectedly, the guided lobby retries after 1, 2 and 4 seconds. Compare the new verification code. Messages and file transfers are never replayed automatically.
- Both terminal views accept `/send PATH` (up to 2,800 bytes), `/file PATH` (1 byte to 64 MiB) and `/save PATH`. Save the latest verified file before another arrives or the conversation ends. Existing paths cannot be overwritten.

## Limits and verification

Run `mesh start` for the contact lobby and `/box USERNAME` for the Textual view.
Local and relay credentials are stored separately. The default relay is preconfigured.
Identity recovery requires an encrypted backup from the original device.

Tests exercise HTTP and WebSocket connections against a local relay, including
mutual TLS, renewal, contact authorization and transfer integrity. The six-pair
Tailscale workflow exercises direct messaging. It does not test the hosted relay.
Offline queues, read receipts and password recovery remain unsupported.

## Deploy a test relay on Render

Create a Blueprint from the Mesh GitHub repository in Render, review the
resources and deploy it. The repository's render.yaml creates a web service
and Postgres database. Once the service's /ready endpoint reports ready, set
its HTTPS address on each client using mesh cloud config.

The Blueprint uses free plans for testing. The free database expires after
30 days and the web service can sleep after inactivity. Use persistent paid
plans and backups for important accounts. This deployment creates a new account
database. Existing local relay accounts do not automatically move to it.
