"""TLS certifikáty: vlastnoručne podpísaný pri inštalácii a nahranie vlastného cez admin rozhranie."""
from __future__ import annotations

import datetime as dt
import ipaddress
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .config import Config

CERT_NAME = "server.crt.pem"
KEY_NAME = "server.key.pem"
SELF_SIGNED_MARK = "selfsigned.mark"


class CertError(ValueError):
    pass


@dataclass
class CertInfo:
    subject: str
    issuer: str
    not_after: str
    not_before: str
    sans: list[str]
    self_signed: bool
    days_left: int
    fingerprint: str


def _active(cfg: Config) -> tuple[Path, Path]:
    return cfg.cert_dir / CERT_NAME, cfg.cert_dir / KEY_NAME


def has_cert(cfg: Config) -> bool:
    c, k = _active(cfg)
    return c.exists() and k.exists()


def generate_self_signed(cfg: Config, hostname: str, days: int = 3650) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    sans: list[x509.GeneralName] = [x509.DNSName(hostname), x509.DNSName("localhost")]
    try:
        sans.append(x509.IPAddress(ipaddress.ip_address(hostname)))
    except ValueError:
        pass
    sans.append(x509.IPAddress(ipaddress.ip_address("127.0.0.1")))
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=days))
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    _write(cfg, cert.public_bytes(serialization.Encoding.PEM), _key_pem(key))
    (cfg.cert_dir / SELF_SIGNED_MARK).write_text("1")


def _key_pem(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def _write(cfg: Config, cert_pem: bytes, key_pem: bytes) -> None:
    cfg.cert_dir.mkdir(parents=True, exist_ok=True)
    c, k = _active(cfg)
    if c.exists() and k.exists():
        bak = cfg.cert_dir / "previous"
        bak.mkdir(exist_ok=True)
        shutil.copy2(c, bak / CERT_NAME)
        shutil.copy2(k, bak / KEY_NAME)
    c.write_bytes(cert_pem)
    k.write_bytes(key_pem)
    try:
        os.chmod(k, 0o600)
    except OSError:
        pass
    mark = cfg.cert_dir / SELF_SIGNED_MARK
    if mark.exists():
        mark.unlink()


def install_uploaded(cfg: Config, cert_bytes: bytes, key_bytes: bytes | None, password: str | None) -> CertInfo:
    """Overí a nainštaluje certifikát (.pfx/.p12 alebo PEM reťaz + kľúč)."""
    pw = password.encode() if password else None
    certs: list[x509.Certificate] = []
    key = None
    if _looks_pem(cert_bytes):
        certs = x509.load_pem_x509_certificates(cert_bytes)
        if key_bytes is None:
            try:
                key = serialization.load_pem_private_key(cert_bytes, pw)
            except Exception as e:
                raise CertError("Chýba súkromný kľúč (.key).") from e
        else:
            try:
                key = serialization.load_pem_private_key(key_bytes, pw)
            except TypeError as e:
                raise CertError("Kľúč je zašifrovaný, zadaj heslo.") from e
            except Exception as e:
                raise CertError("Súkromný kľúč sa nepodarilo načítať (očakáva sa PEM).") from e
    else:
        try:
            key, leaf, extra = pkcs12.load_key_and_certificates(cert_bytes, pw)
        except Exception as e:
            raise CertError("Súbor .pfx sa nepodarilo otvoriť (zlé heslo alebo formát).") from e
        if key is None or leaf is None:
            raise CertError("Súbor .pfx neobsahuje certifikát aj kľúč.")
        certs = [leaf] + list(extra or [])
    if not certs or key is None:
        raise CertError("Certifikát alebo kľúč chýba.")
    leaf = _pick_leaf(certs, key)
    now = dt.datetime.now(dt.timezone.utc)
    if leaf.not_valid_after_utc < now:
        raise CertError("Certifikát už vypršal.")
    if leaf.not_valid_before_utc > now + dt.timedelta(minutes=5):
        raise CertError("Certifikát ešte nie je platný.")
    ordered = [leaf] + [c for c in certs if c is not leaf]
    chain_pem = b"".join(c.public_bytes(serialization.Encoding.PEM) for c in ordered)
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    _write(cfg, chain_pem, key_pem)
    return describe(cfg)


def _pick_leaf(certs: list[x509.Certificate], key) -> x509.Certificate:
    pub = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    for c in certs:
        cp = c.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        if cp == pub:
            return c
    raise CertError("Súkromný kľúč nepatrí k certifikátu.")


def _looks_pem(data: bytes) -> bool:
    return b"-----BEGIN" in data[:2048]


def revert_to_self_signed(cfg: Config) -> CertInfo:
    generate_self_signed(cfg, cfg.hostname)
    return describe(cfg)


def describe(cfg: Config) -> CertInfo | None:
    c, _ = _active(cfg)
    if not c.exists():
        return None
    cert = x509.load_pem_x509_certificates(c.read_bytes())[0]
    try:
        sans = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = [str(v) for v in sans.get_values_for_type(x509.DNSName)] + [
            str(v) for v in sans.get_values_for_type(x509.IPAddress)
        ]
    except x509.ExtensionNotFound:
        names = []
    left = (cert.not_valid_after_utc - dt.datetime.now(dt.timezone.utc)).days
    return CertInfo(
        subject=cert.subject.rfc4514_string(), issuer=cert.issuer.rfc4514_string(),
        not_after=cert.not_valid_after_utc.strftime("%Y-%m-%d"), not_before=cert.not_valid_before_utc.strftime("%Y-%m-%d"),
        sans=names, self_signed=(cfg.cert_dir / SELF_SIGNED_MARK).exists() or cert.subject == cert.issuer,
        days_left=left, fingerprint=cert.fingerprint(hashes.SHA256()).hex(":").upper(),
    )
