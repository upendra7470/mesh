"""Move a Mesh identity without sending its private key to the relay."""

import os
import ssl
import tempfile
from hashlib import scrypt
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mesh.chat import ChatError
from mesh.cloud.client import API, account_identity, identity_path
from mesh.cloud.transport import fingerprint

MAGIC = b"mesh-backup-v1\n"


def backup_cipher(passphrase: str, salt: bytes) -> AESGCM:
    key = scrypt(
        passphrase.encode(), salt=salt, n=2**15, r=8, p=1, dklen=32, maxmem=64 * 1024**2
    )
    return AESGCM(key)


def binding(api: API, name: str) -> bytes:
    # The relay already stores the public certificate. Bind the encrypted key
    # to the authenticated account, even if the relay's domain later changes.
    return MAGIC + name.encode("ascii") + bytes.fromhex(fingerprint(api.certificate))


def backup(api: API, name: str, path: Path, passphrase: str) -> None:
    if not 12 <= len(passphrase.strip()) <= 128:
        raise ChatError("Use a backup passphrase of 12–128 characters.")
    directory = account_identity(api, name)
    salt, nonce = os.urandom(16), os.urandom(12)
    cipher = backup_cipher(passphrase, salt)
    encrypted = cipher.encrypt(
        nonce, (directory / "key.pem").read_bytes(), binding(api, name)
    )
    with path.open("xb") as file:
        file.write(MAGIC + salt + nonce + encrypted)


def restore(api: API, name: str, path: Path, passphrase: str) -> None:
    with path.open("rb") as file:
        data = file.read(8193)
    if not data.startswith(MAGIC) or not len(MAGIC) + 44 < len(data) <= 8192:
        raise ChatError("Invalid Mesh backup.")
    payload = data[len(MAGIC) :]
    cipher = backup_cipher(passphrase, payload[:16])
    try:
        key = cipher.decrypt(payload[16:28], payload[28:], binding(api, name))
    except InvalidTag as error:
        raise ChatError(
            "Wrong backup passphrase, account, or damaged backup."
        ) from error

    target = identity_path(api.origin, name)
    if target.exists():
        raise ChatError(
            "An identity directory already exists. Restore on a clean device."
        )
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        directory = Path(temp)
        cert_file, key_file = directory / "cert.pem", directory / "key.pem"
        cert_file.write_text(api.certificate, encoding="ascii")
        key_file.write_bytes(key)
        key_file.chmod(0o600)
        # OpenSSL checks that the restored key belongs to the account certificate.
        ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_cert_chain(cert_file, key_file)
        directory.rename(target)
