from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from routermon.config import Config
from routermon.db import Database, now_str
from routermon.security import Vault, hash_password
from routermon.web.app import create_app

PW = "Test-password-123"


@pytest.fixture
def cfg(tmp_path):
    c = Config(data_dir=str(tmp_path / "data"), hostname="monitor.example.local", driver="fixture")
    c.path = str(tmp_path / "config.json")
    c.ensure_dirs()
    return c


@pytest.fixture
def env(cfg):
    restarts: list[int] = []
    app = create_app(cfg, restart_hook=lambda: restarts.append(1))
    db: Database = app.state.db
    vault: Vault = app.state.vault
    now = datetime.now()
    with db.connect() as c:
        for i, aet in enumerate(["router-a", "router-b"]):
            c.execute("INSERT INTO routers(aet,label,base_url,username,password_enc,created_at) VALUES(?,?,?,?,?,?)",
                      (aet, "", f"http://10.0.0.{i + 1}/x/index.html", "reader", vault.encrypt("secret"), now_str()))
        rid = c.execute("SELECT id FROM routers WHERE aet='router-a'").fetchone()["id"]
        for uname, role in [("admin", "admin"), ("lab", "laborant"), ("mkt", "marketing"), ("eko", "ekonom"), ("rec", "recepcia"), ("dr", "lekar")]:
            c.execute("INSERT INTO users(username,display_name,pw_hash,role,created_at) VALUES(?,?,?,?,?)", (uname, uname, hash_password(PW), role, now_str()))
        rec = c.execute("SELECT id FROM users WHERE username='rec'").fetchone()["id"]
        c.execute("INSERT INTO user_scopes(user_id,router_id,site) VALUES(?,?,?)", (rec, rid, "site-1.example"))
        dr = c.execute("SELECT id FROM users WHERE username='dr'").fetchone()["id"]
        c.execute("INSERT INTO user_scopes(user_id,router_id,site) VALUES(?,?,?)", (dr, rid, "site-2.example"))
        for n, (site, name) in enumerate([("site-1.example", "PACIENT-A Test"), ("site-2.example", "PACIENT-B Test"), ("site-1.example", "PACIENT-C Test")]):
            t = (now - timedelta(hours=n + 1)).strftime("%Y-%m-%d %H:%M:%S")
            c.execute("""INSERT INTO transfers(router_id,source,direction,party,started_at,ended_at,completed,patient_name,study_uid,
                         modalities,description,series,images,size_bytes,uniq) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (rid, "history", "recv", site, t, t, 1, name, f"1.2.{n}", "MR", "Hlava", 2, 100, 50_000_000, f"u{n}"))
        c.execute("INSERT INTO fc_snapshots(router_id,ts,dest,dest_name,studies,size_bytes,created_at,max_attempts) VALUES(?,?,?,?,?,?,?,?)",
                  (rid, now_str(), "dest-1.example", "Ambulancia A", 1, 1000, (now - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S"), 1187))
        c.execute("INSERT INTO alerts(router_id,kind,key,severity,message,first_seen,last_seen) VALUES(?,?,?,?,?,?,?)",
                  (rid, "stuck", "dest-1.example", "error", "dest-1.example: 1 štúdia čaká 5 dní", now_str(), now_str()))
    return app, restarts


def make_client(app, user: str | None = None) -> TestClient:
    cl = TestClient(app, base_url="https://testserver")
    if user:
        r = cl.post("/login", data={"username": user, "password": PW}, follow_redirects=False)
        assert r.status_code == 303, r.text
    return cl


def csrf_of(client: TestClient, path: str = "/") -> str:
    html = client.get(path).text
    m = re.search(r'name="csrf" value="([^"]+)"', html)
    assert m, "csrf token sa nenašiel"
    return m.group(1)
