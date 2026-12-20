"""Derive a dedicated mailbox key and sign its public half with the account identity."""

import base64
import json
from hashlib import sha256

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from nacl.exceptions import CryptoError
from nacl.public import Box, PrivateKey, PublicKey

from mesh.chat import ChatError
from mesh.cloud.renewal import certificate


def binding(name, public):
    return b"mesh-mail-v1\0" + name.encode() + b"\0" + public


def keys(home, name):
    raw = (home / "key.pem").read_bytes()
    key = serialization.load_pem_private_key(raw, None)
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise ChatError("Unsupported identity")
    private = PrivateKey(
        HKDF(
            algorithm=hashes.SHA256(), length=32, salt=None, info=b"mesh-box-v1"
        ).derive(raw)
    )
    public = bytes(private.public_key)
    signature = key.sign(binding(name, public), ec.ECDSA(hashes.SHA256()))
    return private, {"public": public.hex(), "signature": signature.hex()}


def verify(name, pem, bundle):
    key = certificate(pem).public_key()
    if not isinstance(key, ec.EllipticCurvePublicKey):
        raise ChatError("Unsupported identity")
    try:
        public = bytes.fromhex(bundle["public"])
        key.verify(
            bytes.fromhex(bundle["signature"]),
            binding(name, public),
            ec.ECDSA(hashes.SHA256()),
        )
        return PublicKey(public)
    except (KeyError, ValueError, TypeError, InvalidSignature) as exc:
        raise ChatError("Untrusted inbox key.") from exc


def code(a, b):
    digest = sha256(":".join(sorted((a, b))).encode()).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 100000000:08d}"


def seal(box: Box, sender, recipient, mid, kind, text):
    raw = json.dumps(
        [1, sender, recipient, mid, kind, text], ensure_ascii=False
    ).encode()
    if len(raw) > 5800:
        raise ChatError("Message too large.")
    return base64.b64encode(box.encrypt(raw)).decode()


def unseal(box: Box, item):
    try:
        raw = box.decrypt(base64.b64decode(item["body"], validate=True))
        v, s, r, mid, kind, text = json.loads(raw)
        if (
            [v, s, r, mid] != [1, item["sender"], item["recipient"], item["mid"]]
            or not isinstance(kind, str)
            or not isinstance(text, str)
        ):
            raise ValueError
        return kind, text
    except (CryptoError, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ChatError("Message integrity check failed.") from exc
