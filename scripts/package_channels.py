"""Build channel manifests and a .deb from a stable release's native binaries."""

import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def generate(folder: Path, tag: str):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Expected a stable version tag")
    version = tag[1:]
    repo = "https://github.com/upendra7470/mesh"
    base = f"{repo}/releases/download/{tag}"
    mac = folder / "mesh-macOS-ARM64"
    win = folder / "mesh-Windows-X64.exe"
    linux = folder / "mesh-Linux-X64"

    def sha(path):
        with path.open("rb") as data:
            return hashlib.file_digest(data, "sha256").hexdigest()

    (folder / "mesh.rb").write_text(f"""class Mesh < Formula
  desc "Encrypted terminal messaging"
  homepage "{repo}"
  version "{version}"
  depends_on :macos
  depends_on arch: :arm64
  url "{base}/{mac.name}"
  sha256 "{sha(mac)}"

  def install
    bin.install "{mac.name}" => "mesh"
  end

  test do
    assert_match version.to_s, shell_output("#{{bin}}/mesh --version")
  end
end
""")
    (
        folder / f"Upendra7470.Mesh-{version}.yaml"
    ).write_text(f"""PackageIdentifier: Upendra7470.Mesh
PackageVersion: '{version}'
PackageLocale: en-US
Publisher: Upendra7470
PackageName: Mesh
License: MIT
ShortDescription: Encrypted terminal messaging
PackageUrl: {repo}
InstallerType: portable
Commands:
  - mesh
Installers:
  - Architecture: x64
    InstallerUrl: {base}/{win.name}
    InstallerSha256: {sha(win).upper()}
ManifestType: singleton
ManifestVersion: 1.6.0
""")
    with tempfile.TemporaryDirectory() as root:
        Path(root).chmod(0o755)
        control = Path(root) / "DEBIAN"
        control.mkdir()
        (control / "control").write_text(f"""Package: mesh-lan
Version: {version}
Architecture: amd64
Maintainer: Upendra7470 <upendra7470@users.noreply.github.com>
Depends: libc6
Description: Encrypted terminal messaging
""")
        target = Path(root) / "usr/bin/mesh"
        target.parent.mkdir(parents=True)
        shutil.copyfile(linux, target)
        target.chmod(0o755)
        subprocess.run(
            [
                "dpkg-deb",
                "--build",
                "--root-owner-group",
                root,
                str(folder / f"mesh-lan_{version}_amd64.deb"),
            ],
            check=True,
        )


if __name__ == "__main__":
    generate(Path(sys.argv[1]), sys.argv[2])
