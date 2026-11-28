from __future__ import annotations

import datetime as dt
import socket
import ssl
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from conftest import csrf_of, make_client
from routermon import mailer


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _issue(tmp_path, ca, ca_key, aki: bool):
    now = dt.datetime.now(dt.timezone.utc)
    key = ec.generate_private_key(ec.SECP256R1())
    b = (x509.CertificateBuilder().subject_name(_name("mail.example.local")).issuer_name(ca.subject).public_key(key.public_key())
         .serial_number(2).not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=30))
         .add_extension(x509.SubjectAlternativeName([x509.DNSName("mail.example.local")]), critical=False))
    if aki:
        b = b.add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
    srv = b.sign(ca_key, hashes.SHA256())
    (tmp_path / "s.crt").write_bytes(srv.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "s.key").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


@pytest.fixture
def pki(tmp_path):
    now = dt.datetime.now(dt.timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = (x509.CertificateBuilder().subject_name(_name("Interna CA")).issuer_name(_name("Interna CA")).public_key(ca_key.public_key())
          .serial_number(1).not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=30))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False).sign(ca_key, hashes.SHA256()))
    _issue(tmp_path, ca, ca_key, aki=True)
    return ca.public_bytes(serialization.Encoding.PEM), ca.public_bytes(serialization.Encoding.DER), tmp_path, ca, ca_key


def _serve(tmp_path):
    sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    sctx.load_cert_chain(tmp_path / "s.crt", tmp_path / "s.key")
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(5)

    def run():
        while True:
            try:
                c, _ = srv.accept()
                with sctx.wrap_socket(c, server_side=True) as t:
                    t.recv(1)
            except Exception:  # noqa: BLE001
                pass
            except BaseException:
                return
    threading.Thread(target=run, daemon=True).start()
    return srv


def _connect(ctx, port, host):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw, ctx.wrap_socket(raw, server_hostname=host) as t:
        t.send(b"x")


def test_internal_ca_modes(pki):
    pem, der, tmp, *_ = pki
    srv = _serve(tmp)
    port = srv.getsockname()[1]
    try:
        with pytest.raises(ssl.SSLError):  # systemove CA internu CA nepoznaju
            _connect(mailer.tls_context({"tls_verify": "system"}), port, "mail.example.local")
        _connect(mailer.tls_context({"tls_verify": "ca", "ca_pem": pem.decode()}), port, "mail.example.local")
        # mena sa nezhoduju (napr. server volany podla IP): chyba, ak sa meno overuje, inak OK
        with pytest.raises(ssl.SSLError):
            _connect(mailer.tls_context({"tls_verify": "ca", "ca_pem": pem.decode(), "check_host": True}), port, "other.example.local")
        _connect(mailer.tls_context({"tls_verify": "ca", "ca_pem": pem.decode(), "check_host": False}), port, "other.example.local")
        _connect(mailer.tls_context({"tls_verify": "none"}), port, "whatever")
        _connect(mailer.tls_context({"tls_verify": "ca", "ca_pem": pem.decode(), "legacy_tls": True}), port, "mail.example.local")
        with pytest.raises(ValueError):
            mailer.tls_context({"tls_verify": "ca", "ca_pem": ""})
    finally:
        srv.close()


def test_parse_ca_pem_der_and_garbage(pki):
    pem, der, *_ = pki
    assert "Interna CA" in mailer.parse_ca(pem)[1] and "Interna CA" in mailer.parse_ca(der)[1]
    with pytest.raises(ValueError):
        mailer.parse_ca(b"nie je certifikat")


def test_ca_upload_via_admin(env, pki):
    app, _ = env
    pem, *_ = pki
    import io
    cl = make_client(app, "admin")
    tok = csrf_of(cl, "/admin/settings?s=email")
    r = cl.post("/admin/email/ca", data={"csrf": tok}, files={"ca_file": ("ca.crt", io.BytesIO(pem))}, follow_redirects=False)
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    page = cl.get("/admin/settings?s=email").text
    assert "Interna CA" in page and 'value="ca" selected' in page.replace("\n", " ").replace("  ", " ")
    bad = cl.post("/admin/email/ca", data={"csrf": tok}, files={"ca_file": ("x.crt", io.BytesIO(b"nic"))}, follow_redirects=False)
    assert "err=" in bad.headers["location"]
    cl.post("/admin/email/ca", data={"csrf": tok, "clear": "1"}, follow_redirects=False)
    assert "Interna CA" not in cl.get("/admin/settings?s=email").text


def test_old_ca_without_authority_key_id(pki):
    pem, _, tmp, ca, ca_key = pki
    _issue(tmp, ca, ca_key, aki=False)  # tak vyzeraju stare interne CA
    srv = _serve(tmp)
    try:
        _connect(mailer.tls_context({"tls_verify": "ca", "ca_pem": pem.decode(), "legacy_tls": True}), srv.getsockname()[1], "mail.example.local")
    finally:
        srv.close()
