"""Renew the TLS certificate while keeping the original identity and backup."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey

from mesh.chat import ChatError


def certificate(pem: str) -> x509.Certificate:
    return x509.load_pem_x509_certificate(pem.encode("ascii"))


def validate_renewal(original: str, renewed: str) -> None:
    anchor = certificate(original)
    leaf = certificate(renewed)
    now = datetime.now(UTC)

    def public_key(cert: x509.Certificate) -> bytes:
        return cert.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )

    if (
        public_key(leaf) != public_key(anchor)
        or not leaf.not_valid_before_utc <= now < leaf.not_valid_after_utc
        or leaf.not_valid_after_utc > now + timedelta(days=366)
    ):
        raise ChatError("Invalid certificate renewal or changed identity.")
    try:
        leaf.verify_directly_issued_by(anchor)
    except (InvalidSignature, ValueError, TypeError) as error:
        raise ChatError("Invalid renewal signature.") from error


def renew_if_due(directory: Path, original: str, current: str) -> str | None:
    now = datetime.now(UTC)
    if certificate(current).not_valid_after_utc > now + timedelta(days=30):
        if current != original:
            validate_renewal(original, current)
        return None
    key = serialization.load_pem_private_key(
        (directory / "key.pem").read_bytes(), password=None
    )
    if not isinstance(key, EllipticCurvePrivateKey):
        raise ChatError("Unsupported identity key.")
    name = certificate(original).subject
    renewed = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=365))
        .sign(key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
        .decode("ascii")
    )
    validate_renewal(original, renewed)
    return renewed
