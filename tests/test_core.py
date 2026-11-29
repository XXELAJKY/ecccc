from __future__ import annotations

import datetime as dt
import time

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from routermon import certs
from routermon.collector.drivers import Snapshot
from routermon.collector.service import evaluate_alerts, store_snapshot
from routermon.db import Database
from routermon.security import Principal, Vault, hash_password, read_session, sign_session, verify_password


def test_password_hash():
    h = hash_password("dlhe-heslo-123")
    assert verify_password("dlhe-heslo-123", h) and not verify_password("zle", h) and not verify_password("x", "garbage")


def test_session_sign_and_expiry():
    k = b"k" * 32
    assert read_session(k, sign_session(k, {"u": 1, "exp": time.time() + 60}))["u"] == 1
    assert read_session(k, sign_session(k, {"u": 1, "exp": time.time() - 1})) is None
    tok = sign_session(k, {"u": 1, "exp": time.time() + 60})
    assert read_session(k, tok[:-1] + ("0" if tok[-1] != "0" else "1")) is None
    assert read_session(b"x" * 32, tok) is None


def test_vault_roundtrip(cfg):
    v = Vault(cfg)
    assert v.decrypt(v.encrypt("tajne")) == "tajne" and v.encrypt("") == ""
    assert Vault(cfg).decrypt(v.encrypt("a")) == "a"  # kľúč sa uchová na disku


def test_principal_scope():
    p = Principal("r", "recepcia", scopes=[(1, "a"), (1, "b"), (2, None)])
    assert p.router_ids([1, 2, 3]) == [1, 2] and p.site_filter(1) == ["a", "b"] and p.site_filter(2) is None and p.site_filter(3) == []
    assert Principal("a", "admin").site_filter(5) is None


# ---- certifikáty ---------------------------------------------------------------------------
def _make_cert(days=30, cn="monitor.example.local"):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - dt.timedelta(days=60)).not_valid_after(now + dt.timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(cn)]), critical=False).sign(key, hashes.SHA256()))
    return key, cert


def test_self_signed_and_describe(cfg):
    certs.generate_self_signed(cfg, "monitor.example.local")
    info = certs.describe(cfg)
    assert info.self_signed and "monitor.example.local" in info.sans and info.days_left > 3000


def test_upload_pfx_and_pem(cfg):
    key, cert = _make_cert()
    pfx = pkcs12.serialize_key_and_certificates(b"x", key, cert, None, serialization.BestAvailableEncryption(b"pw"))
    info = certs.install_uploaded(cfg, pfx, None, "pw")
    assert not info.self_signed or info.subject.endswith("example.local")
    with pytest.raises(certs.CertError):
        certs.install_uploaded(cfg, pfx, None, "zle-heslo")
    pem = cert.public_bytes(serialization.Encoding.PEM)
    kpem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    assert certs.install_uploaded(cfg, pem, kpem, None).days_left in (29, 30)
    other, _ = _make_cert()
    with pytest.raises(certs.CertError, match="nepatrí"):
        certs.install_uploaded(cfg, pem, other.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()), None)
    with pytest.raises(certs.CertError, match="vypršal"):
        k2, c2 = _make_cert(days=-1)
        certs.install_uploaded(cfg, c2.public_bytes(serialization.Encoding.PEM), k2.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()), None)


def test_cert_backup_kept(cfg):
    certs.generate_self_signed(cfg, "a.example.local")
    key, cert = _make_cert()
    certs.install_uploaded(cfg, cert.public_bytes(serialization.Encoding.PEM), key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()), None)
    assert (cfg.cert_dir / "previous" / certs.CERT_NAME).exists()


# ---- zber a upozornenia --------------------------------------------------------------------
def _snapshot(created: str) -> Snapshot:
    th = ["Date", "Sender", "Patient", "Patient ident.", "UID", "Modalities", "Description", "# of Series", "# of Images", "Size", "Completed", "Start time", "End time"]
    return Snapshot(
        grids={"history": {"headers": th, "rows": [["2026-05-01 10:05", "site-1.example", "PACIENT Test", "999", "1.2.3", "MR", "Hlava", "2", "100", "50 MiB", "Yes", "2026-05-01 10:04:00", "2026-05-01 10:05:00"]]},
               "sent": {"headers": ["Date", "Recipient", "Patient", "UID", "Modalities", "# of Series"], "rows": [["2026-05-01 11:00", "site-2.example", "PACIENT Test", "1.2.9", "MR", "3"]]}},
        fwcache={"headers": ["Order", "Destination", "Destination Name", "Size", "# of Studies", "Created"], "rows": [["1", "dest-1.example", "Ambulancia A", "177.99 MiB", "1", created]]},
        fw_items={"dest-1.example": {"headers": ["Order", "Patient", "UID", "To send", "Send attempts"], "rows": [["1", "X", "1.2.3", "461", "1187"]]}},
        log_text="2026-05-01 10:00:01,100 ERROR [t] x.DcmCStoreForwardPlugin: Error creating association to [dest-1.example@10.0.0.20:2380] from [router-a]\nA-ASSOCIATE-RJ[result: 1 - rejected-permanent, source: 1 - service-user, reason: 7 - called-AE-title-not-recognized]]\n",
    )


def test_store_and_alerts(cfg):
    db = Database(cfg)
    db.init()
    now = dt.datetime(2026, 5, 6, 12, 0, 0)
    with db.connect() as c:
        c.execute("INSERT INTO routers(aet,base_url,created_at,stuck_hours) VALUES('router-a','http://x','2026-01-01 00:00:00',4)")
        rid = c.execute("SELECT id FROM routers").fetchone()["id"]
        s1 = store_snapshot(c, rid, _snapshot("2026-05-01 12:00:00"), cfg, now)
        s2 = store_snapshot(c, rid, _snapshot("2026-05-01 12:00:00"), cfg, now + dt.timedelta(minutes=2))
        assert s1["transfers"] == 2 and s2["transfers"] == 0 and s1["log"] == 1 and s2["log"] == 0  # idempotentné
        dirs = {r["direction"] for r in c.execute("SELECT direction FROM transfers")}
        assert dirs == {"recv", "sent"}
        assert c.execute("SELECT max_attempts FROM fc_snapshots ORDER BY id DESC").fetchone()[0] == 1187
        evaluate_alerts(c, c.execute("SELECT * FROM routers").fetchone(), now)
        a = c.execute("SELECT * FROM alerts WHERE resolved_at IS NULL").fetchall()
        assert len(a) == 1 and "AE title cieľa nerozpoznaný" in a[0]["message"] and "1187 pokusov" in a[0]["message"]
        evaluate_alerts(c, c.execute("SELECT * FROM routers").fetchone(), now)
        assert c.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1  # bez duplicity
        # nová snímka: cieľ zmizol z Forward cache, upozornenie sa vyrieši
        empty = Snapshot(fwcache={"headers": ["Destination"], "rows": []})
        store_snapshot(c, rid, empty, cfg, now + dt.timedelta(minutes=5))
        evaluate_alerts(c, c.execute("SELECT * FROM routers").fetchone(), now + dt.timedelta(minutes=5))
        assert c.execute("SELECT COUNT(*) FROM alerts WHERE resolved_at IS NULL").fetchone()[0] == 0


def test_young_item_is_not_alert(cfg):
    db = Database(cfg)
    db.init()
    now = dt.datetime(2026, 5, 6, 12, 0, 0)
    with db.connect() as c:
        c.execute("INSERT INTO routers(aet,base_url,created_at,stuck_hours) VALUES('router-a','http://x','2026-01-01 00:00:00',4)")
        rid = c.execute("SELECT id FROM routers").fetchone()["id"]
        store_snapshot(c, rid, _snapshot("2026-05-06 11:00:00"), cfg, now)
        evaluate_alerts(c, c.execute("SELECT * FROM routers").fetchone(), now)
        assert c.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0


def test_aux_modalities_excluded_from_stats(env_like=None):
    from routermon.db import aux_only
    assert aux_only("XC") == 1 and aux_only("SR") == 1 and aux_only("PR, DOC") == 1 and aux_only("SR\\PR") == 1
    assert aux_only("MR") == 0 and aux_only("MR,SR") == 0 and aux_only("") == 0 and aux_only(None) == 0
