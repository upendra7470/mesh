#!/usr/bin/env bash
# Exercise the native client without any Python runtime.
set -euo pipefail
mesh="$1"
tmp="$(mktemp -d)"
host= guest=
cleanup() {
  [ -z "$host" ] || kill "$host" 2>/dev/null || true
  [ -z "$guest" ] || kill "$guest" 2>/dev/null || true
  rm -rf "$tmp"
}
trap cleanup EXIT
export MESH_HOME="$tmp/config"
wait_for() {
  local file="$1" pattern="$2"
  for ((i=0; i<200; i++)); do
    if grep -Eq "$pattern" "$file"; then return; fi
    sleep 0.05
  done
  cat "$file" >&2
  echo "Timed out waiting for $pattern" >&2
  return 1
}
"$mesh" profile --name Alice > "$tmp/profile1"
"$mesh" profile --name Bob > "$tmp/profile2"
test "$(grep 'Peer ID:' "$tmp/profile1")" = "$(grep 'Peer ID:' "$tmp/profile2")"
printf 'alice\nsecret\nsecret\n' | "$mesh" register
printf 'bob\nsecret\nsecret\n' | "$mesh" register
if printf 'alice\nwrong\n' | "$mesh" offline --bind 127.0.0.1 --port 0; then
  echo "Incorrect password was accepted" >&2; exit 1
fi

mkfifo "$tmp/host.in" "$tmp/guest.in"
exec 3<>"$tmp/host.in" 4<>"$tmp/guest.in"
"$mesh" chat < "$tmp/host.in" > "$tmp/host.log" 2>&1 &
host=$!
wait_for "$tmp/host.log" '^Invite: '
invite="$(sed -n 's/^Invite: //p' "$tmp/host.log")"
IFS=/ read -r endpoint fingerprint token <<< "$invite"
if [ "${fingerprint:0:1}" = 0 ]; then wrong=1; else wrong=0; fi
if printf '%s/%s%s/%s\n' "$endpoint" "$wrong" "${fingerprint:1}" "$token" | "$mesh" join > "$tmp/reject" 2>&1; then
  echo "Wrong certificate accepted" >&2; exit 1
fi
grep -q 'certificate does not match' "$tmp/reject"
if [ "${token:0:1}" = A ]; then wrong=B; else wrong=A; fi
if printf '%s/%s/%s%s\n' "$endpoint" "$fingerprint" "$wrong" "${token:1}" | "$mesh" join > "$tmp/reject" 2>&1; then
  echo "Wrong token accepted" >&2; exit 1
fi
grep -q 'declined this invite' "$tmp/reject"
"$mesh" join < "$tmp/guest.in" > "$tmp/guest.log" 2>&1 &
guest=$!
printf '%s\n' "$invite" >&4
wait_for "$tmp/host.log" 'Connected.'
wait_for "$tmp/guest.log" 'Connected.'
printf 'hello from guest\n' >&4
wait_for "$tmp/host.log" 'Peer: hello from guest'
printf 'hello from host\n' >&3
wait_for "$tmp/guest.log" 'Peer: hello from host'
printf '/quit\n' >&4
wait "$guest"; guest=
wait_for "$tmp/host.log" 'Peer disconnected.'
wait "$host"; host=
echo "Native certificate pinning, invitation authentication and chat passed."

"$mesh" offline --bind 127.0.0.1 --port 0 < "$tmp/host.in" > "$tmp/host.log" 2>&1 &
host=$!
printf 'alice\nsecret\n' >&3
wait_for "$tmp/host.log" 'On the other computer run:'
port="$(sed -n 's/^.*--port \([0-9]*\)$/\1/p' "$tmp/host.log")"
"$mesh" offline 127.0.0.1 --port "$port" < "$tmp/guest.in" > "$tmp/guest.log" 2>&1 &
guest=$!
printf 'bob\nsecret\n' >&4
wait_for "$tmp/host.log" 'Verification code: [0-9]{8}'
wait_for "$tmp/guest.log" 'Verification code: [0-9]{8}'
test "$(grep 'Verification code:' "$tmp/host.log" | sed 's/.*Verification code: //')" = "$(grep 'Verification code:' "$tmp/guest.log" | sed 's/.*Verification code: //')"
printf 'y\n' >&3
printf 'y\n' >&4
wait_for "$tmp/host.log" 'Connected. Chatting with bob'
wait_for "$tmp/guest.log" 'Connected. Chatting with alice'
printf 'hello\n' >&4
wait_for "$tmp/host.log" 'bob: hello'
printf 'hi\n' >&3
wait_for "$tmp/guest.log" 'alice: hi'
printf '/quit\n' >&4
wait "$guest"; guest=
wait_for "$tmp/host.log" 'bob disconnected.'
wait "$host"; host=
echo "Native local account storage, profile and direct verification passed."
