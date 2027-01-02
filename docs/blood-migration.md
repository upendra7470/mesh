# Mesh Blood migration (phase 1)

This draft is **not a replacement Mesh client**. The supported Python application
and deployment remain in place. The checked-in Blood package targets compiler
**0.0.30**, the release available when the migration began. Blood is pre-alpha;
Windows support is experimental and Intel macOS is cross-compile-only according
to the upstream [README](https://github.com/anomalyco/blood/tree/v0.0.30).

## Run the native code

Install the [pinned Blood toolchain](https://github.com/anomalyco/blood/releases/tag/v0.0.30)
and Clang 16+ on Linux, or Clang 18+/Apple Clang 17+ on Apple Silicon macOS.

```sh
cd blood
blood check
blood test --engine native
blood build -o mesh-platform-matrix
```

The native executable provides the four commands previously provided by
`scripts/platform_matrix.py`: `plan [selection]`, `route`, `result`, and
`summary [selection]`. It works with the same GitHub Actions environment
variables and artifact filenames. Two Linux-only workflow jobs now use the
native utility; the peer jobs still use the original Python utility until the
new executable is validated for all three supported operating systems.

```sh
# From the repository root, exercise the existing contract against both versions.
uv run --locked pytest tests/test_platform_matrix.py
MESH_MATRIX_BINARY="$PWD/blood/mesh-platform-matrix" uv run --locked pytest tests/test_platform_matrix.py
```

## What is ported

| Original | Blood port | Status |
| --- | --- | --- |
| `scripts/platform_matrix.py` | `blood/platform_matrix.blood` | Native Linux executable; planner and summary adopted in full-platform workflow |
| `src/mesh/config.py` | `blood/config.blood` | Platform and environment path rules; named-user tilde expansion explicitly unsupported |
| `src/mesh/cloud/attachments.py` | `blood/attachments.blood` | Small attachment encoding, decoding and bounded regular-file reads |
| `src/mesh/chat.py`, `src/mesh/cloud/transport.py`, `src/mesh/cloud/conversation.py` | `blood/protocol.blood` | Direct line frames, encrypted transport **plaintext** format, escaping, IPv4 and command validation; no socket/TLS implementation |
| `src/mesh/cloud/transfers.py` | `blood/attachments.blood` | Transfer metadata only |
| `src/mesh/cloud/delivery.py`, `src/mesh/cloud/resume.py` | `blood/delivery.blood` | Delivery identifiers, plaintext frames, resume offset bounds; not encrypted persistence or acknowledgements |

The Blood library modules other than the matrix utility are **not yet connected to
the shipped client**. They form a tested foundation rather than an alternative
insecure transport. Blood's lint reports unwired exports for those modules; the
warning is intentional at this stage.

The attachment codec uses strict canonical RFC 4648 base64 (stricter than
Python's `validate=True` for noncanonical pad bits). The delivery offset parser
accepts only ASCII decimal digits; the Python parser also accepts Unicode
decimal digits, though Mesh itself sends ASCII. The config port resolves
`~` and `~/` against the supplied home but fails explicitly for `~user`.
File attachment reads are restricted to bounded regular files. The matrix tool
emits compact JSON and concise errors rather than Python tracebacks.

## Remaining migration, by subsystem

The baseline is 74 tracked Python files (50 under `src/mesh`, eight scripts,
16 test files), 9,693 lines total. Do not remove the Python implementation until
the following are implemented and verified.

| Subsystem | Source areas | Native implementation direction and required validation |
| --- | --- | --- |
| CLI and local auth | `cli.py`, `accounts.py`, `identity.py`, `__main__.py`, `config.py` | Preserve every argparse command/flag, all existing account/profile SQLite schemas, scrypt parameters, password bounds and native prompt handling. Use audited compatible KDF binding; test upgrade and concurrent registration. |
| Direct/LAN/Tailscale | `chat.py`, `discovery.py`, `hybrid.py`, `lobby.py`, `offline.py`, `online.py`, `network/direct.py` | Blood sockets/tasks plus native mDNS/interface enumeration bindings; preserve presence protocol, trust/pins, discovery, timeouts, framing, routes and WebRTC. |
| Cloud application and relay | `cloud/cli.py`, `cloud/client.py`, `cloud/server.py`, `cloud/store.py`, `cloud/federation.py`, `cloud/routes.py`, `cloud/rooms.py`, `cloud/lan.py`, `cloud/renewal.py` | Investigate Blood HTTP/WebSocket, SQL/PostgreSQL and TLS packages. Keep API routes, session semantics, federated routing, authentication and migrations compatible. |
| Secure live transport and persistence | `cloud/transport.py`, `cloud/delivery.py`, `cloud/history.py`, `cloud/recovery.py`, `cloud/resume.py`, `cloud/transfers.py`, `security/mail.py`, `security/link.py`, `storage/journal.py`, `relay/mail.py` | Preserve nested TLS 1.3 with mutual authentication and pinned certificates, ALPN, session verification, AES-GCM/HKDF formats, Argon2, libsodium boxes and encrypted journal compatibility. Do not replace these with unaudited primitives. |
| Inbox and terminal UX | `core/session.py`, `messaging/inbox.py`, `messaging/groups.py`, `messaging/media.py`, `cloud/conversation.py`, `cloud/tui.py`, `ui/inbox.py` | Blood TUI package, OS-specific secure credential vault, QR/native media bindings. Preserve full Unicode search, sanitization, media bounds, group membership and encrypted inbox semantics. |
| Updates, packaging and tests | `doctor.py`, `update.py`, `scripts/`, `tests/`, CI, Docker, deployment and manifests | Keep release artifact names, SHA-256/update checks and platform smoke tests; replace PyInstaller and uv only after native binaries are compatible. Port integration harnesses and tests. |

Blood 0.0.30's first-party catalog includes HTTP/WebSockets, TLS, SQL/SQLite,
PostgreSQL, terminal UI, image and audio libraries. Searches for first-party
mDNS, QR, WebRTC and keychain packages returned no matches. The upstream
crypto/TLS guide recommends the AWS-LC backend for real applications (its
Blood wrapper is not independently audited). The current Python protocols use
specific primitives and wire formats; availability of compatible bindings must
be demonstrated through interoperability tests, not assumed.

## Acceptance criteria for removing Python

- All existing client commands and the `mesh-cloud` relay work without a Python
  runtime, including upgrading existing account and encrypted storage data.
- Old and new clients interoperate using existing wire protocols without
  weakening encryption, certificate pinning, peer verification or local
  credential storage.
- Original automated test behaviors and six live platform pairings pass on the
  native code. No use of unaudited crypto for production.
- macOS, Linux and Windows binaries, relay image, packaging/release workflows
  and installation/update documentation are verified.
