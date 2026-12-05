"""Ephemeral user-space TLS certificate generator for the local loopback test proxy.

All keys and certificates are generated fresh per test run strictly inside the
caller's temporary `state_dir` and passed to child processes via standard user-space
env vars (`SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `NODE_EXTRA_CA_CERTS`).
Nothing is ever installed into OS trust stores or `/etc/hosts`.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import ssl
import tempfile
import threading
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


class EphemeralLoopbackTls:
    """Per-run ephemeral CA + cached per-hostname TLS server contexts for CONNECT tunneling."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.ca_cert_path = self.state_dir / "ephemeral-ca.pem"
        self.ca_bundle_path = self.state_dir / "ephemeral-ca-bundle.pem"
        self._leaf_dir = self.state_dir / "leaf-certs"
        self._leaf_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._contexts: dict[str, ssl.SSLContext] = {}

        self._ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = datetime.datetime.now(datetime.UTC)
        subject = x509.Name(
            [
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Unity Gateway Local Mock Test CA"),
                x509.NameAttribute(NameOID.COMMON_NAME, "ug-mock-loopback-ephemeral-ca"),
            ]
        )
        self._ca_cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(self._ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .sign(self._ca_key, hashes.SHA256())
        )
        ca_pem = self._ca_cert.public_bytes(serialization.Encoding.PEM)
        self.ca_cert_path.write_bytes(ca_pem)

        # Build a combined CA bundle (ephemeral CA + certifi if available) for SSL_CERT_FILE.
        bundle_parts = [ca_pem]
        try:
            import certifi

            bundle_parts.append(Path(certifi.where()).read_bytes())
        except Exception:
            pass
        self.ca_bundle_path.write_bytes(b"\n".join(bundle_parts))

        spki_der = self._ca_key.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        self.ca_spki_sha256 = base64.b64encode(hashlib.sha256(spki_der).digest()).decode("ascii")

    def ssl_context_for_host(self, hostname: str) -> ssl.SSLContext:
        cleaned = hostname.strip().lower().strip("[]")
        with self._lock:
            existing = self._contexts.get(cleaned)
            if existing is not None:
                return existing

            leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            now = datetime.datetime.now(datetime.UTC)
            subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cleaned)])
            leaf_cert = (
                x509.CertificateBuilder()
                .subject_name(subject)
                .issuer_name(self._ca_cert.subject)
                .public_key(leaf_key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(minutes=5))
                .not_valid_after(now + datetime.timedelta(days=1))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(
                    x509.SubjectAlternativeName([x509.DNSName(cleaned)]),
                    critical=False,
                )
                .add_extension(
                    x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
                    critical=False,
                )
                .sign(self._ca_key, hashes.SHA256())
            )
            cert_pem = leaf_cert.public_bytes(serialization.Encoding.PEM)
            key_pem = leaf_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
            with tempfile.NamedTemporaryFile(
                dir=self._leaf_dir, prefix="leaf-", suffix=".pem", delete=False
            ) as fh:
                fh.write(cert_pem)
                fh.write(key_pem)
                leaf_path = Path(fh.name)

            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=str(leaf_path))
            self._contexts[cleaned] = ctx
            return ctx
