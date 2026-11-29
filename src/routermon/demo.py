"""Syntetické ukážkové dáta na vyskúšanie rozhrania bez skutočného routera."""
from __future__ import annotations

import random
from datetime import datetime, timedelta

from .config import Config
from .db import Database, now_str
from .security import Vault, hash_password

MODS = ["MR", "CT", "DX", "US", "PR,MR", "MR,SR", "CT,SR"]
SITES = [f"site-{i}.example" for i in range(1, 7)]


def seed_demo(db: Database, cfg: Config, vault: Vault, password: str) -> None:
    rnd = random.Random(7)
    now = datetime.now()
    with db.connect() as c:
        for i, aet in enumerate(["router-a", "router-b", "router-c"]):
            if c.execute("SELECT 1 FROM routers WHERE aet=?", (aet,)).fetchone():
                continue
            c.execute("INSERT INTO routers(aet,label,base_url,username,password_enc,created_at,last_ok_at) VALUES(?,?,?,?,?,?,?)",
                      (aet, f"Ukážkový router {i + 1}", f"http://10.0.0.{10 + i}/demo/index.html", "reader", vault.encrypt("x"), now_str(), now_str()))
        for rid in [r["id"] for r in c.execute("SELECT id FROM routers")]:
            for n in range(260):
                t = now - timedelta(minutes=rnd.randint(0, 60 * 24 * 40))
                site = rnd.choice(SITES)
                direction = rnd.choice(["recv", "recv", "sent"])
                imgs = rnd.randint(1, 900)
                c.execute(
                    """INSERT OR IGNORE INTO transfers(router_id,source,direction,party,started_at,ended_at,completed,patient_name,
                       study_uid,modalities,description,series,images,size_bytes,uniq) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (rid, "history" if direction == "recv" else "received", direction, site, t.strftime("%Y-%m-%d %H:%M:%S"),
                     (t + timedelta(seconds=rnd.randint(2, 300))).strftime("%Y-%m-%d %H:%M:%S"), 1, f"PACIENT-{rnd.randint(1, 9999):04d} Test",
                     f"1.2.3.{rid}.{n}", rnd.choice(MODS), rnd.choice(["Hlava", "Pater", "Koleno", "Hrudník"]), rnd.randint(1, 8), imgs,
                     imgs * 400_000, f"demo-{rid}-{n}"),
                )
        r1 = c.execute("SELECT id FROM routers WHERE aet='router-a'").fetchone()["id"]
        c.execute("INSERT INTO fc_snapshots(router_id,ts,dest,dest_name,studies,size_bytes,created_at,max_attempts,to_send) VALUES(?,?,?,?,?,?,?,?,?)",
                  (r1, now_str(), "dest-1.example", "Ambulancia A", 1, 186_000_000, (now - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S"), 1187, 461))
        c.execute("INSERT OR IGNORE INTO log_events(router_id,ts,level,source,message,dest,reason,uniq) VALUES(?,?,?,?,?,?,?,?)",
                  (r1, now_str(), "ERROR", "DcmCStoreForwardPlugin", "Error creating association to [dest-1.example@10.0.0.20:2380]", "dest-1.example",
                   "called-AE-title-not-recognized", "demo-log-1"))
        for uname, role in [("admin", "admin"), ("laborant", "laborant"), ("marketing", "marketing"), ("ekonom", "ekonom"), ("lekar", "lekar"), ("recepcia", "recepcia")]:
            if not c.execute("SELECT 1 FROM users WHERE username=?", (uname,)).fetchone():
                c.execute("INSERT INTO users(username,display_name,pw_hash,role,created_at) VALUES(?,?,?,?,?)",
                          (uname, uname.capitalize() + " (ukážka)", hash_password(password), role, now_str()))
        for uname in ("recepcia", "lekar"):
            rec = c.execute("SELECT id FROM users WHERE username=?", (uname,)).fetchone()["id"]
            if not c.execute("SELECT 1 FROM user_scopes WHERE user_id=?", (rec,)).fetchone():
                c.execute("INSERT INTO user_scopes(user_id,router_id,site) VALUES(?,?,?)", (rec, r1, "site-1.example"))
                if uname == "recepcia":
                    c.execute("INSERT INTO user_scopes(user_id,router_id,site) VALUES(?,?,?)", (rec, r1, "site-2.example"))
    from .collector.service import evaluate_alerts
    with db.connect() as c:
        for r in c.execute("SELECT * FROM routers").fetchall():
            evaluate_alerts(c, r, now)
