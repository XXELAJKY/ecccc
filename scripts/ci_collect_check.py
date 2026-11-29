"""Pomocník pre CI: pridá router smerujúci na simulovanú stránku a overí, že zber (beží pod službou) naplnil databázu.
Použitie: ROUTERMON_CONFIG=... python ci_collect_check.py seed|check|mock"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
PORT = 18999
URL = f"http://127.0.0.1:{PORT}/index.html"

if sys.argv[1] == "mock":
    import http.server

    import mock_router
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), mock_router._H)
    srv.serve_forever()

from routermon.config import load_config  # noqa: E402
from routermon.db import Database  # noqa: E402
from routermon.security import Vault  # noqa: E402

cfg = load_config()
db = Database(cfg)
if sys.argv[1] == "seed":
    vault = Vault(cfg)
    with db.connect() as c:
        c.execute("INSERT INTO routers(aet,base_url,username,password_enc,created_at,stuck_hours) VALUES('router-ci',?,?,?,'2026-01-01 00:00:00',4)",
                  (URL, "reader", vault.encrypt("secret")))
    print("router pridany")
else:
    end = time.time() + float(os.environ.get("WAIT", "240"))
    while time.time() < end:
        with db.connect() as c:
            n = c.execute("SELECT COUNT(*) FROM transfers").fetchone()[0]
            r = c.execute("SELECT last_error, last_ok_at FROM routers").fetchone()
        if n >= 131:
            print(f"OK: prenosov {n}, posledny zber {r['last_ok_at']}")
            sys.exit(0)
        time.sleep(5)
    print(f"ZLYHALO: prenosov {n}, chyba routera: {r['last_error'] if r else None}")
    sys.exit(1)
