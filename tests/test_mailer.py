from __future__ import annotations

import smtplib
from datetime import datetime

import pytest

from routermon import mailer
from routermon.security import Vault, load_role_config, save_role_config

SENT: list = []
CALLS: list = []


class FakeSMTP:
    def __init__(self, host, port, timeout=None, context=None):
        CALLS.append(("init", type(self).__name__, host, port, context is not None))

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def starttls(self, context=None): CALLS.append(("starttls", context is not None))
    def login(self, u, p): CALLS.append(("login", u, p))
    def send_message(self, msg): SENT.append(msg)


class FakeSMTP_SSL(FakeSMTP):
    pass


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    SENT.clear(); CALLS.clear()
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP_SSL)


def _settings(vault, **kw):
    d = dict(mailer.DEFAULT_SMTP)
    d.update(host="smtp.example.local", user="mailer", password_enc=vault.encrypt("tajne"), sender="monitor@example.local", recipients=["a@example.local"], **kw)
    return d


def test_ssl_465_and_starttls(env):
    app, _ = env
    v: Vault = app.state.vault
    mailer.send_mail(_settings(v), v, "S", "text")
    assert ("init", "FakeSMTP_SSL", "smtp.example.local", 465, True) in CALLS and ("login", "mailer", "tajne") in CALLS
    CALLS.clear()
    mailer.send_mail(_settings(v, security="starttls", port=587), v, "S", "text")
    assert ("init", "FakeSMTP", "smtp.example.local", 587, False) in CALLS and ("starttls", True) in CALLS
    with pytest.raises(ValueError):
        mailer.send_mail(dict(mailer.DEFAULT_SMTP), v, "S", "t")


def test_summary_has_no_patient_names(env):
    app, _ = env
    with app.state.db.connect() as c:
        subj, text, html = mailer.build_summary(c, 7, datetime.now())
    assert "router-a: prijaté 3" in text and "PACIENT" not in text + html and "Správa neobsahuje mená" in text


def test_process_sends_summary_once_and_alert_repeat(env):
    app, _ = env
    v: Vault = app.state.vault
    now = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
    with app.state.db.connect() as c:
        mailer.save_settings(c, _settings(v, daily=True, daily_time="07:00"))
        mailer.process(c, v, now)
        n1 = len(SENT)
        mailer.process(c, v, now)  # druhy beh v ten isty den nic neposle
        assert len(SENT) == n1 and n1 == 2  # 1x upozornenie (zaseknute) + 1x denny suhrn
        subjects = [m["Subject"] for m in SENT]
        assert any("upozornenie" in s for s in subjects) and any("denný súhrn" in s for s in subjects)


def test_error_backs_off(env, monkeypatch):
    app, _ = env
    v: Vault = app.state.vault
    def boom(*a, **k): raise smtplib.SMTPAuthenticationError(535, b"bad")
    monkeypatch.setattr(mailer, "send_mail", boom)
    now = datetime.now()
    with app.state.db.connect() as c:
        mailer.save_settings(c, _settings(v))
        mailer.process(c, v, now)
        assert "535" in mailer.get_setting(c, "smtp_last_error")
        calls = []
        monkeypatch.setattr(mailer, "send_mail", lambda *a, **k: calls.append(1))
        mailer.process(c, v, now)  # este v odstupe 10 minut
        assert calls == []


def test_personal_mails_are_scoped_per_user(env):
    app, _ = env
    v: Vault = app.state.vault
    now = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
    import json
    with app.state.db.connect() as c:
        s = _settings(v, daily=False, daily_time="07:00")
        s["recipients"] = []  # bez spolocneho zoznamu
        mailer.save_settings(c, s)
        uid = {r["username"]: r["id"] for r in c.execute("SELECT id, username FROM users")}
        for name, mail in (("rec", "rec@example.local"), ("dr", "dr@example.local"), ("lab", "lab@example.local")):
            c.execute("UPDATE users SET email=? WHERE id=?", (mail, uid[name]))
            mailer.set_setting(c, f"usermail_{uid[name]}", json.dumps({"daily": True, "alerts": True}))
        c.execute("INSERT INTO user_scopes(user_id,router_id,site) VALUES(?,?,?)",
                  (uid["dr"], c.execute("SELECT id FROM routers WHERE aet='router-a'").fetchone()["id"], "dest-1.example"))
        mailer.process(c, v, now)
        n1 = len(SENT)
        mailer.process(c, v, now)
        assert len(SENT) == n1  # druhy beh nic neposle
        first = list(SENT)
        rc = load_role_config(c)
        rc["lekar"]["perms"] = set(rc["lekar"]["perms"]) | {"fwcache"}
        save_role_config(c, rc)
        c.execute("DELETE FROM settings WHERE key LIKE 'ulast_%'")
        SENT.clear()
        mailer.process(c, v, now)  # po pridani prava Forward Cache dostane lekar aj upozornenie za svoje ciele
        late = [m.get_body(("plain",)).get_content() for m in SENT if m["To"] == "dr@example.local"]
        assert any("dest-1.example" in t for t in late)
        SENT.clear()
    by = {}
    for m in first:
        by.setdefault(m["To"], []).append(m.get_body(("plain",)).get_content())
    assert set(by) == {"rec@example.local", "dr@example.local", "lab@example.local"}
    rec = "\n".join(by["rec@example.local"])
    assert "router-a: prijaté 2" in rec and "router-b" not in rec and "dest-1.example" not in rec and "PACIENT" not in rec
    dr = "\n".join(by["dr@example.local"])
    assert "router-a: prijaté 1" in dr and "dest-1.example" not in dr  # lekar nema pravo na Forward Cache
    lab = "\n".join(by["lab@example.local"])
    assert "router-a: prijaté 3" in lab and "router-b" in lab and "dest-1.example" in lab


def test_user_mail_form(env):
    from conftest import csrf_of, make_client
    app, _ = env
    cl = make_client(app, "admin")
    with app.state.db.connect() as c:
        rid = c.execute("SELECT id FROM users WHERE username='rec'").fetchone()["id"]
    tok = csrf_of(cl, "/admin/users")
    r = cl.post(f"/admin/users/{rid}/update", data={"csrf": tok, "role": "recepcia", "email": "", "active": "1", "um_daily": "1"}, follow_redirects=False)
    assert "err=" in r.headers["location"]  # bez e-mailu sa nezapne
    r = cl.post(f"/admin/users/{rid}/update", data={"csrf": tok, "role": "recepcia", "email": "rec@example.local", "active": "1", "um_weekly": "1", "um_alerts": "1"}, follow_redirects=False)
    assert "msg=" in r.headers["location"]
    with app.state.db.connect() as c:
        assert mailer.user_mail_prefs(c, rid) == {"daily": False, "weekly": True, "monthly": False, "alerts": True}
    assert "Osobné e-maily" in cl.get("/admin/users").text
