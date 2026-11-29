from __future__ import annotations

import io

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
import datetime as dt

from conftest import PW, csrf_of, make_client


def test_login_required_and_failure(env):
    app, _ = env
    cl = make_client(app)
    r = cl.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    bad = cl.post("/login", data={"username": "admin", "password": "zle"})
    assert bad.status_code == 401
    assert cl.get("/healthz").json()["status"] == "ok"


def test_admin_pages_render(env):
    app, _ = env
    cl = make_client(app, "admin")
    assert "Prijaté štúdie" in cl.get("/").text
    for p in ("/?p=today", "/?p=30d", "/?p=year", "/routers/router-a", "/routers/router-a?tab=sent", "/routers/router-a?tab=fc", "/routers/router-a?tab=log",
              "/admin/users", "/admin/settings?s=routers", "/admin/settings?s=email", "/admin/settings?s=server", "/admin/settings?s=api"):
        r = cl.get(p)
        assert r.status_code == 200, p
    d = cl.get("/routers/router-a").text
    assert "PACIENT-A Test" in d
    assert "dest-1.example" in cl.get("/routers/router-a?tab=fc").text


def test_roles_mask_names_and_scope(env):
    app, _ = env
    assert "PACIENT-A Test" in make_client(app, "lab").get("/routers/router-a").text
    mk = make_client(app, "mkt").get("/routers/router-a").text
    assert "PACIENT-A Test" not in mk and "skryté" in mk
    rec = make_client(app, "rec")
    t = rec.get("/routers/router-a").text
    assert "PACIENT-A Test" in t and "PACIENT-C Test" in t and "PACIENT-B Test" not in t  # len pridelené pracovisko
    assert rec.get("/routers/router-b").status_code == 404  # nepridelený router
    assert "dest-1.example" not in rec.get("/routers/router-a?tab=fc").text  # fc sa nezobrazí, spadne na prijaté


def test_forbidden_for_non_admin(env):
    app, _ = env
    for u in ("lab", "mkt", "eko", "rec"):
        cl = make_client(app, u)
        assert cl.get("/admin/users").status_code == 403, u
        assert cl.get("/admin/settings").status_code == 403, u
    assert "Zaseknuté" not in make_client(app, "mkt").get("/").text
    assert "Prenesený objem" not in make_client(app, "mkt").get("/").text
    assert "Prenesený objem" in make_client(app, "eko").get("/").text


def test_csrf_required(env):
    app, _ = env
    cl = make_client(app, "admin")
    r = cl.post("/admin/users/create", data={"csrf": "zly", "username": "x", "role": "admin", "password": "dlhe-heslo-123"})
    assert r.status_code == 403
    tok = csrf_of(cl, "/admin/users")
    r = cl.post("/admin/users/create", data={"csrf": tok, "username": "newbie", "role": "laborant", "password": "dlhe-heslo-123"}, follow_redirects=False)
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    weak = cl.post("/admin/users/create", data={"csrf": tok, "username": "weak", "role": "laborant", "password": "kratke"}, follow_redirects=False)
    assert "err=" in weak.headers["location"]
    assert make_client(app, None).post("/login", data={"username": "newbie", "password": "dlhe-heslo-123"}, follow_redirects=False).status_code == 303


def test_api_tokens_and_permissions(env):
    app, _ = env
    cl = make_client(app, "admin")
    tok = csrf_of(cl, "/admin/settings?s=api")
    r = cl.post("/admin/tokens/create", data={"csrf": tok, "name": "monitoring", "role": "marketing"})
    assert r.status_code == 200
    import re
    raw = re.search(r"rm_[\w\-]+", r.text).group(0)
    anon = make_client(app)
    h = {"Authorization": f"Bearer {raw}"}
    assert anon.get("/api/v1/me", headers=h).json()["role"] == "marketing"
    assert anon.get("/api/v1/routers", headers=h).status_code == 200
    assert anon.get("/api/v1/routers/router-a/forward-cache", headers=h).status_code == 403
    tr = anon.get("/api/v1/routers/router-a/transfers?dir=recv", headers=h).json()
    assert tr["total"] == 3 and all(x["patient"] is None for x in tr["rows"])
    st = anon.get("/api/v1/routers/router-a/stats?p=7d", headers=h).json()
    assert st["received"] == 3 and "volume" not in st  # marketing nevidí objemy
    assert anon.get("/api/v1/me").status_code == 401
    assert anon.get("/api/v1/me", headers={"Authorization": "Bearer rm_nope"}).status_code == 401


def test_rss_and_alerts_api(env):
    app, _ = env
    cl = make_client(app, "lab")
    assert cl.get("/api/v1/alerts").json()[0]["aet"] == "router-a"
    x = cl.get("/rss/alerts.xml")
    assert x.status_code == 200 and "<rss" in x.text and "dest-1.example" in x.text
    assert "application/rss+xml" in x.headers["content-type"]
    assert make_client(app).get("/rss/alerts.xml").status_code == 401


def _cert_files():
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "monitor.example.local")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(5)
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=90)).sign(key, hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM), key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def test_cert_upload_via_admin_triggers_restart(env):
    app, restarts = env
    cl = make_client(app, "admin")
    tok = csrf_of(cl, "/admin/settings?s=server")
    crt, key = _cert_files()
    r = cl.post("/admin/cert/upload", data={"csrf": tok}, files={"cert_file": ("c.pem", io.BytesIO(crt)), "key_file": ("k.pem", io.BytesIO(key))}, follow_redirects=False)
    assert r.status_code == 303 and "msg=" in r.headers["location"] and restarts == [1]
    bad = cl.post("/admin/cert/upload", data={"csrf": tok}, files={"cert_file": ("c.pem", io.BytesIO(crt)), "key_file": ("k.pem", io.BytesIO(b"nie je kluc"))}, follow_redirects=False)
    assert "err=" in bad.headers["location"] and restarts == [1]
    page = cl.get("/admin/settings?s=server").text
    assert "monitor.example.local" in page and "zostáva 8" in page


def test_router_save_encrypts_password(env):
    app, _ = env
    cl = make_client(app, "admin")
    tok = csrf_of(cl, "/admin/settings?s=routers")
    r = cl.post("/admin/routers/save", data={"csrf": tok, "aet": "router-z", "base_url": "http://10.0.0.99/x", "username": "reader", "password": "supertajne", "interval_min": "2", "stuck_hours": "4", "enabled": "on"}, follow_redirects=False)
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    with app.state.db.connect() as c:
        enc = c.execute("SELECT password_enc FROM routers WHERE aet='router-z'").fetchone()[0]
    assert enc and "supertajne" not in enc and app.state.vault.decrypt(enc) == "supertajne"
    assert "supertajne" not in cl.get("/admin/settings?s=routers").text


def test_search_patient(env):
    app, _ = env
    lab = make_client(app, "lab")
    r = lab.get("/routers/router-a?q=pacient-b")
    assert "PACIENT-B Test" in r.text and "PACIENT-A Test" not in r.text
    assert "PACIENT-A Test" in lab.get("/routers/router-a?q=pacient+a").text
    assert "0 záznamov" in lab.get("/routers/router-a?q=neexistuje").text
    assert "0 záznamov" in lab.get("/routers/router-a?q=%25").text  # % sa nepovažuje za zástupný znak
    # recepcia vidí len svoje pracovisko, aj pri hľadaní
    rec = make_client(app, "rec")
    assert "PACIENT-B Test" not in rec.get("/routers/router-a?q=pacient").text
    # marketing nemôže hľadať podľa mena (nesmie ho vidieť, ani odvodiť)
    mk = make_client(app, "mkt")
    assert "0 záznamov" in mk.get("/routers/router-a?q=pacient").text
    assert mk.get("/routers/router-a?q=site-2").text.count("site-2.example") >= 1


def test_search_ignores_diacritics(env):
    app, _ = env
    with app.state.db.connect() as c:
        c.execute("UPDATE transfers SET patient_name='Kováč Ján' WHERE study_uid='1.2.0'")
    assert "Kováč Ján" in make_client(app, "lab").get("/routers/router-a?q=kovac+jan").text
    assert make_client(app, "lab").get("/api/v1/routers/router-a/transfers?q=KOVÁČ").json()["total"] == 1


def test_sender_stats(env):
    app, _ = env
    d = make_client(app, "lab").get("/api/v1/routers/router-a/senders?dir=recv&p=7d").json()
    assert d["studies"] == 3 and d["total"] == 2 and d["rows"][0]["party"] == "site-1.example" and d["rows"][0]["n"] == 2
    assert d["rows"][0]["share"] == 66.7 and d["volume"]
    page = make_client(app, "lab").get("/routers/router-a?tab=senders").text
    assert "site-1.example" in page and "site-2.example" in page and "q=site-1.example" in page
    assert "Žiadne prenosy" in make_client(app, "lab").get("/routers/router-a?tab=senders&dir=sent").text  # prázdny zoznam sa vykreslí
    # marketing nevidí objem
    mk = make_client(app, "mkt").get("/api/v1/routers/router-a/senders").json()
    assert mk["volume"] == "" and mk["rows"][0]["size"] == "" and mk["rows"][0]["size_bytes"] is None
    # recepcia len svoje pracovisko
    rc = make_client(app, "rec").get("/api/v1/routers/router-a/senders").json()
    assert [x["party"] for x in rc["rows"]] == ["site-1.example"] and rc["studies"] == 2
    assert make_client(app, "rec").get("/api/v1/routers/router-b/senders").status_code == 404


def test_login_throttle_and_inactive_user(env):
    app, _ = env
    cl = make_client(app)
    codes = [cl.post("/login", data={"username": "lab", "password": "zle"}).status_code for _ in range(7)]
    assert codes[0] == 401 and codes[-1] in (429, 403), codes  # po 5 neúspechoch sa prihlásenie zablokuje
    assert cl.post("/login", data={"username": "lab", "password": "Test-password-123"}).status_code != 303  # ani správne heslo počas zámku
    # deaktivovaný používateľ sa neprihlási a existujúca relácia prestane platiť
    other = make_client(app, "eko")
    assert other.get("/").status_code == 200
    with app.state.db.connect() as c:
        c.execute("UPDATE users SET active=0 WHERE username='eko'")
    assert other.get("/", follow_redirects=False).status_code == 303
    assert make_client(app).post("/login", data={"username": "eko", "password": "Test-password-123"}).status_code == 401


def test_revoked_token_and_logout(env):
    import re
    app, _ = env
    cl = make_client(app, "admin")
    tok = csrf_of(cl, "/admin/settings?s=api")
    r = cl.post("/admin/tokens/create", data={"csrf": tok, "name": "x", "role": "laborant"})
    raw = re.search(r"rm_[\w\-]+", r.text).group(0)
    anon = make_client(app)
    assert anon.get("/api/v1/me", headers={"Authorization": f"Bearer {raw}"}).status_code == 200
    with app.state.db.connect() as c:
        c.execute("UPDATE api_tokens SET revoked_at='2026-01-01 00:00:00'") if "revoked_at" in [x[1] for x in c.execute("PRAGMA table_info(api_tokens)")] else c.execute("DELETE FROM api_tokens")
    assert anon.get("/api/v1/me", headers={"Authorization": f"Bearer {raw}"}).status_code == 401
    lab = make_client(app, "lab")
    t = csrf_of(lab, "/")
    lab.post("/logout", data={"csrf": t}, follow_redirects=False)
    assert lab.get("/", follow_redirects=False).status_code == 303


def test_security_headers_and_no_secrets_in_pages(env):
    app, _ = env
    r = make_client(app, "admin").get("/admin/settings?s=routers")
    assert r.headers.get("x-content-type-options") == "nosniff" and r.headers.get("x-frame-options") == "DENY" and "default-src 'self'" in r.headers.get("content-security-policy", "")
    assert "secret" not in r.text.lower().replace("secure", "")


def test_aux_objects_not_counted(env):
    app, _ = env
    with app.state.db.connect() as c:
        c.execute("UPDATE transfers SET modalities='SR' WHERE study_uid='1.2.0'")
        c.execute("UPDATE transfers SET modalities='MR,SR' WHERE study_uid='1.2.1'")
    lab = make_client(app, "lab")
    assert lab.get("/api/v1/routers/router-a/transfers?dir=recv&p=7d").json()["total"] == 2
    assert lab.get("/api/v1/routers/router-a/senders?dir=recv&p=7d").json()["studies"] == 2


def test_aux_modalities_not_in_overview_mix(env):
    app, _ = env
    with app.state.db.connect() as c:
        c.execute("UPDATE transfers SET modalities='MR,SR,PR'")
    from routermon.stats import overview
    from routermon.security import Principal
    with app.state.db.connect() as c:
        d = overview(c, Principal("a", "admin"), "7d", __import__("datetime").datetime.now())
    keys = {m["k"] for m in d["mods"]}
    assert keys == {"MR"}


def test_default_period_is_today(env):
    app, _ = env
    cl = make_client(app, "lab")
    # 3 prenosy z fixture su 1-3 hodiny stare; pri 'Dnes' sa zobrazia len tie z dneska, 7d ich zobrazi vsetky
    assert cl.get("/").status_code == 200 and cl.get("/routers/router-a").status_code == 200
    assert "Prijaté (Dnes)" in cl.get("/routers/router-a").text
    assert "Prijaté (7 dní)" in cl.get("/routers/router-a?p=7d").text


def test_send_stats_button(env, monkeypatch):
    from routermon import mailer
    app, _ = env
    sent = []
    monkeypatch.setattr(mailer, "send_mail", lambda s, v, subj, text, html=None, to=None: sent.append((subj, to)))
    cl = make_client(app, "admin")
    tok = csrf_of(cl, "/admin/settings?s=email")
    assert "Odoslať štatistiky" in cl.get("/admin/settings?s=email").text
    r = cl.post("/admin/email/send-stats", data={"csrf": tok, "days": "7", "to": "a@firma.sk; b@firma.sk"}, follow_redirects=False)
    assert "msg=" in r.headers["location"] and sent[-1][1] == ["a@firma.sk", "b@firma.sk"] and "týždenný" in sent[-1][0]
    r = cl.post("/admin/email/send-stats", data={"csrf": tok, "days": "1", "to": ""}, follow_redirects=False)
    assert "msg=" in r.headers["location"] and sent[-1][1] is None
    r = cl.post("/admin/email/send-stats", data={"csrf": tok, "days": "1", "to": "zle"}, follow_redirects=False)
    assert "err=" in r.headers["location"] and len(sent) == 2
    assert make_client(app, "mkt").post("/admin/email/send-stats", data={"csrf": "x", "days": "1"}).status_code in (302, 303, 403)


def test_export_stats_csv(env):
    app, _ = env
    cl = make_client(app, "admin")
    assert "Export štatistík" in cl.get("/?p=30d").text
    r = cl.get("/export/stats.csv?p=year&by=day&by=org&by=mod&dir=all")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    body = r.content.decode("utf-8-sig")
    head = body.splitlines()[0]
    assert "Deň" in head and "Organizácia" in head and "Modalita" in head and "Štúdií" in head
    assert "patient" not in body.lower() and "uid" not in body.lower()
    day = cl.get("/export/stats.csv?p=year&by=day&dir=recv").content.decode("utf-8-sig").splitlines()[0]
    assert "Organizácia" not in day and "Deň" in day
    assert cl.get("/export/stats.csv?date_from=2026-02-01&date_to=2026-01-01").status_code == 400
    assert cl.get("/export/stats.csv?router=neexistuje").status_code == 404
    assert make_client(app, "dr").get("/export/stats.csv", follow_redirects=False).status_code in (302, 303, 403)
    assert make_client(app, None).get("/export/stats.csv", follow_redirects=False).status_code in (302, 303, 401)
