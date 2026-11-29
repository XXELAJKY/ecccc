"""Beh skutocneho servera pod dohliadacom: vymena certifikatu a zmena portu z webu vedu k restartu a novej konfiguracii."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

PW = "Integracne-heslo-123"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def served_fingerprint(port: int) -> str:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw, ctx.wrap_socket(raw) as t:
        return hashlib.sha256(t.getpeercert(binary_form=True)).hexdigest()


def wait_up(port: int, timeout: float = 40, gone_first: bool = False) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            if httpx.get(f"https://127.0.0.1:{port}/healthz", verify=False, timeout=2).status_code == 200:
                return True
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    return False


def new_cert():
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "monitor.example.local")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(77)
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=90)).sign(key, hashes.SHA256()))
    return (cert.public_bytes(serialization.Encoding.PEM), key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()),
            hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest())


@pytest.fixture
def running(tmp_path):
    port = free_port()
    cfgp = tmp_path / "config.json"
    cfgp.write_text(json.dumps({"data_dir": str(tmp_path / "data"), "port": port, "bind": "127.0.0.1", "hostname": "monitor.example.local", "driver": "fixture"}))
    env = {**os.environ, "ROUTERMON_CONFIG": str(cfgp)}
    cli = [sys.executable, "-m", "routermon.cli", "--config", str(cfgp)]
    subprocess.run(cli + ["init"], env=env, check=True, capture_output=True)
    subprocess.run(cli + ["admin", "--username", "admin", "--password", PW], env=env, check=True, capture_output=True)
    proc = subprocess.Popen([sys.executable, "-m", "routermon.supervisor"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert wait_up(port), "server sa nespustil"
    yield port, proc, tmp_path
    proc.terminate()
    try:
        proc.wait(15)
    except subprocess.TimeoutExpired:
        proc.kill()
    # po ukonceni dohliadaca nesmie ostat bezat dcersky proces na porte
    time.sleep(1)


def login(port: int) -> httpx.Client:
    c = httpx.Client(base_url=f"https://127.0.0.1:{port}", verify=False, timeout=10, follow_redirects=False)
    r = c.post("/login", data={"username": "admin", "password": PW})
    assert r.status_code == 303, r.text
    return c


def csrf(c: httpx.Client, path: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', c.get(path).text).group(1)


def test_cert_upload_restarts_and_serves_new_cert(running):
    port, proc, _ = running
    before = served_fingerprint(port)
    crt, key, fp = new_cert()
    c = login(port)
    r = c.post("/admin/cert/upload", data={"csrf": csrf(c, "/admin/settings?s=server")}, files={"cert_file": ("c.pem", crt), "key_file": ("k.pem", key)})
    assert r.status_code == 303 and "msg=" in r.headers["location"], r.text
    time.sleep(3)
    assert wait_up(port), "server sa po vymene certifikatu nespustil znova"
    after = served_fingerprint(port)
    assert after == fp and after != before
    assert proc.poll() is None  # dohliadac bezi


def test_port_change_takes_effect_after_restart(running):
    port, proc, tmp = running
    new_port = free_port()
    c = login(port)
    tok = csrf(c, "/admin/settings?s=server")
    r = c.post("/admin/server/save", data={"csrf": tok, "hostname": "monitor.example.local", "bind": "127.0.0.1", "port": str(new_port)})
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    c.post("/admin/server/restart", data={"csrf": tok})
    time.sleep(3)
    assert wait_up(new_port), "server sa po zmene portu nespustil na novom porte"
    assert json.loads((tmp / "config.json").read_text())["port"] == new_port
    assert not wait_up(port, timeout=3)


def test_plain_http_redirects_to_https(running):
    port, proc, _ = running
    for method, code in (("GET", b"301"), ("POST", b"308")):
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        s.sendall(f"{method} /admin/users?x=1 HTTP/1.1\r\nHost: monitor.example.local:{port}\r\n\r\n".encode())
        data = s.recv(4096)
        s.close()
        assert data.startswith(b"HTTP/1.1 " + code), data
        assert f"Location: https://monitor.example.local:{port}/admin/users?x=1".encode() in data
    assert httpx.get(f"https://127.0.0.1:{port}/healthz", verify=False, timeout=5).status_code == 200  # HTTPS dalej funguje
