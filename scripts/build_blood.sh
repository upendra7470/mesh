#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
if [ "$(uname -s)" = Darwin ]; then
  openssl_prefix="$(brew --prefix openssl@3)"
  sqlite_prefix="$(brew --prefix sqlite)"
  temp="$(mktemp -d)"
  trap 'rm -rf "$temp"' EXIT
  clang_bin="${BLOOD_CC:-$(command -v clang)}"
  printf '#!/bin/bash\nexec %q -I%q -I%q -L%q -L%q "$@"\n' \
    "$clang_bin" "$openssl_prefix/include" "$sqlite_prefix/include" \
    "$openssl_prefix/lib" "$sqlite_prefix/lib" > "$temp/clang"
  chmod +x "$temp/clang"
  export BLOOD_CC="$temp/clang"
fi
cd "$root/blood"
blood check
blood test --engine native
blood build -o "$root/blood/mesh"
