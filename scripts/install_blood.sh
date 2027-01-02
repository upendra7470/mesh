#!/usr/bin/env bash
# Install the exact compiler used by the Blood migration, without executing a
# remote installer. Verify a pinned release checksum before extracting.
set -euo pipefail
version=0.0.30
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64)
    platform=linux-x86_64
    digest=634709a5df3dcea0b6922ad6d48c426cfe92987f1457c4a13e678ab4915cf1ab
    ;;
  Darwin-arm64)
    platform=macos-arm64
    digest=302e8fa1c7cdf15822870f8c4577eb7fd1f4796f06beedba6f545f2ac55007ed
    ;;
  *) echo "Unsupported Blood migration toolchain host" >&2; exit 1 ;;
esac
dir="${RUNNER_TEMP:?Run this installer in GitHub Actions}/mesh-blood-${version}"
archive="blood-${version}-${platform}.tar.gz"
mkdir -p "$dir"
curl -fsSL --retry 3 "https://github.com/anomalyco/blood/releases/download/v${version}/${archive}" -o "$dir/$archive"
(cd "$dir" && printf '%s  %s\n' "$digest" "$archive" | shasum -a 256 -c -)
tar -xzf "$dir/$archive" -C "$dir"
test -x "$dir/blood"
test -s "$dir/std-store/sysroot.k2"
"$dir/blood" --version
clang --version
printf '%s\n' "$dir" >> "${GITHUB_PATH:?Missing GitHub Actions path file}"
