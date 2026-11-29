"""Diagnostika: spusti prehliadac cez Playwright s viacerymi variantmi a vypise, ktore funguju.
Pouzitie: edge_probe.py <cesta k exe | bundled>"""
import json
import os
import sys
import tempfile

from playwright.sync_api import sync_playwright

exe = sys.argv[1]
base = {} if exe == "bundled" else {"executable_path": exe}
tmp = tempfile.mkdtemp(prefix="probe-")
variants = {
    "predvolene": {},
    "user-data-dir": {"args": ["--user-data-dir=" + os.path.join(tmp, "ud")]},
    "no-sandbox+udd": {"args": ["--no-sandbox", "--user-data-dir=" + os.path.join(tmp, "ud2")]},
}
res = {"whoami": os.environ.get("USERNAME", "?"), "userprofile": os.environ.get("USERPROFILE", "?"), "localappdata": os.environ.get("LOCALAPPDATA", "?"), "temp": os.environ.get("TEMP", "?")}
with sync_playwright() as p:
    for name, kw in variants.items():
        try:
            args = kw.get("args", [])
            udd = [a.split("=", 1)[1] for a in args if a.startswith("--user-data-dir=")]
            if udd:
                rest = [a for a in args if not a.startswith("--user-data-dir=")]
                ctx = p.chromium.launch_persistent_context(udd[0], headless=True, timeout=30000, args=rest, **base)
                pg = ctx.new_page(); pg.goto("data:text/html,<title>ok</title>x"); res[name] = "OK " + pg.title(); ctx.close()
            else:
                b = p.chromium.launch(headless=True, timeout=30000, **base, **kw)
                pg = b.new_page(); pg.goto("data:text/html,<title>ok</title>x"); res[name] = "OK " + pg.title(); b.close()
        except Exception as e:  # noqa: BLE001
            m = str(e).replace("\n", " | ")
            res[name] = "CHYBA ..." + m[-700:]
print(json.dumps(res, indent=1, ensure_ascii=False))
