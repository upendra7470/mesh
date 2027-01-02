# Mesh — Blood native preview

**Experimental, Python-free branch — not a replacement for the full Mesh
application on main.** This is an independently runnable native client written
in [Blood](https://github.com/anomalyco/blood). The TLS and database interfaces
use small C bindings to OpenSSL 3 and SQLite. There is no Python source,
interpreter dependency, uv, or Python package configuration in this branch.

The complete current application (cloud relay, encrypted inbox, automatic
discovery, and deployment) remains available on
[main](https://github.com/upendra7470/mesh/tree/main). The native implementation
does not yet offer these features. Do not deploy this preview as the relay or
replace the installed client until the migration is complete.

## Build and test

Install [Blood 0.0.30](https://github.com/anomalyco/blood/releases/tag/v0.0.30)
and Clang. On Ubuntu/Debian:

```sh
sudo apt install libssl-dev libsqlite3-dev
```

On Apple Silicon macOS:

```sh
brew install openssl@3 sqlite
```

Then, from the repository directory:

```sh
bash scripts/build_blood.sh
./blood/mesh --help
bash scripts/test_blood_client.sh "$PWD/blood/mesh"
```

The build and local integration tests have passed on Linux x86-64.
macOS is configured for CI but not yet verified; Windows is not yet validated.

## Commands

Start an encrypted one-to-one chat and share its entire invite privately:

```sh
./blood/mesh chat --bind 127.0.0.1 --port 0
./blood/mesh join
```

For two computers, specify the host's actual private IPv4 address instead of
127.0.0.1 and ensure the devices can reach the chosen port. Paste the invite in
the join terminal. Both participants can enter messages, use `/who`, or exit
with `/quit`.

Local account and profile storage:

```sh
./blood/mesh register
./blood/mesh profile --name MyLaptop
```

Direct connections with account sign-in and human verification:

```sh
# Host
./blood/mesh offline --bind 127.0.0.1 --port 8765
# Join
./blood/mesh offline 127.0.0.1 --port 8765
```

Compare the verification code on both devices before approving. For Tailscale,
use `online` and the devices' Tailscale IPv4 addresses. This mode has been tested
over loopback for the shared direct protocol, not across a live Tailscale network.

## Migration status

- Native: invite chat, TLS pinning/token checks, direct verification and chat,
  local registration/authentication, profile UUID/name, config directory rules.
- Native library modules: plaintext frame codec, attachment and transfer
  metadata codec, delivery metadata, platform matrix utility.
- Missing: relay and cloud commands, encrypted inbox and keychain/recovery,
  automatic discovery and local lobby, WebRTC, media, updater, installer and
  release parity. Native I/O timeouts and terminal handling need hardening.
- Original account/profile SQLite format and Python client interoperability
  have been checked on Linux for the supported direct commands.

See [migration notes](docs/blood-migration.md) for detailed scope.
The full migration is complete only once all original functionality and
cross-platform tests pass. MIT license, original project identity preserved.
