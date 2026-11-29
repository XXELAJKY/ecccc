"""PlaywrightDriver end-to-end proti simulovanej stránke routera (potrebuje nainštalovaný Chromium/Chrome/Edge)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from mock_router import N_HISTORY, start
from routermon.collector.drivers import DriverError, PlaywrightDriver
from routermon.collector.service import collect_router, evaluate_alerts
from routermon.config import Config
from routermon.db import Database
from routermon.security import Vault


def find_browser() -> str | None:
    p = os.environ.get("ROUTERMON_TEST_BROWSER")
    if p and Path(p).exists():
        return p
    for n in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        w = shutil.which(n)
        if w:
            return w
    return None


BROWSER = find_browser()
pytestmark = pytest.mark.skipif(not BROWSER, reason="nie je dostupný prehliadač")


@pytest.fixture
def router():
    srv, url = start()
    yield {"base_url": url, "username": "reader"}
    srv.shutdown()


def drv(tmp_path) -> tuple[Config, PlaywrightDriver]:
    cfg = Config(data_dir=str(tmp_path / "d"), driver="playwright", browser_executable=BROWSER, browser_args=["--no-sandbox"], browser_timeout_ms=4000)
    return cfg, PlaywrightDriver(cfg, timeout_ms=15000)


def test_login_ok_and_bad_password(router, tmp_path):
    _, d = drv(tmp_path)
    assert "v poriadku" in d.check_login(router, "secret")
    with pytest.raises(DriverError, match="Prihlásenie zlyhalo"):
        d.check_login(router, "zle")


def test_fetch_reads_all_virtualized_rows_and_forward_cache(router, tmp_path):
    _, d = drv(tmp_path)
    snap = d.fetch(router, "secret")
    hist = snap.grids["history"]
    assert len(hist["rows"]) == N_HISTORY, "posúvanie nenačítalo všetky riadky"
    assert hist["rows"][0][2] == "PACIENT-000 Test" and hist["rows"][-1][2] == f"PACIENT-{N_HISTORY - 1:03d} Test"
    assert len({tuple(r) for r in hist["rows"]}) == N_HISTORY  # bez duplicít
    assert len(snap.grids["received"]["rows"]) == 1
    assert [r[1] for r in snap.fwcache["rows"]] == ["dest-1.example", "dest-2.example"]
    assert snap.fw_items["dest-1.example"]["rows"][0][-1] == "1187" and snap.fw_items["dest-2.example"]["rows"][0][-1] == "3"
    assert "called-AE-title-not-recognized" in snap.log_text


def test_collect_router_end_to_end(router, tmp_path):
    cfg, _ = drv(tmp_path)
    db = Database(cfg); db.init(); vault = Vault(cfg)
    with db.connect() as c:
        c.execute("INSERT INTO routers(aet,base_url,username,password_enc,created_at,stuck_hours) VALUES('router-a',?,?,?,'2026-01-01 00:00:00',4)",
                  (router["base_url"], "reader", vault.encrypt("secret")))
        rid = c.execute("SELECT id FROM routers").fetchone()["id"]
    res = collect_router(db, cfg, vault, rid)
    assert "chyba" not in str(res).lower(), res
    with db.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM transfers WHERE direction='recv'").fetchone()[0] == N_HISTORY
        assert c.execute("SELECT COUNT(*) FROM transfers WHERE direction='sent'").fetchone()[0] == 1
        assert c.execute("SELECT last_error FROM routers").fetchone()[0] in (None, "")
        assert c.execute("SELECT COUNT(*) FROM fc_snapshots").fetchone()[0] == 2
        assert c.execute("SELECT COUNT(*) FROM log_events WHERE reason IS NOT NULL").fetchone()[0] == 1
    collect_router(db, cfg, vault, rid)  # druhý zber nesmie duplikovať
    with db.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM transfers").fetchone()[0] == N_HISTORY + 1


def test_wrong_password_sets_error_and_alert(router, tmp_path):
    cfg, _ = drv(tmp_path)
    db = Database(cfg); db.init(); vault = Vault(cfg)
    with db.connect() as c:
        c.execute("INSERT INTO routers(aet,base_url,username,password_enc,created_at) VALUES('router-a',?,?,?,'2026-01-01 00:00:00')",
                  (router["base_url"], "reader", vault.encrypt("zle-heslo")))
        rid = c.execute("SELECT id FROM routers").fetchone()["id"]
    for _ in range(3):
        collect_router(db, cfg, vault, rid)
    with db.connect() as c:
        r = c.execute("SELECT * FROM routers").fetchone()
        assert r["last_error"] and "Prihlásenie" in r["last_error"]
        assert not r["last_ok_at"]
        evaluate_alerts(c, r, __import__("datetime").datetime.now())
        a = c.execute("SELECT kind FROM alerts WHERE resolved_at IS NULL").fetchall()
        assert [x["kind"] for x in a] == ["router_down"], "po 3 zlyhaniach sa čaká upozornenie router_down"


def test_failed_launch_does_not_poison_thread(cfg):
    """Po zlyhanom spustení prehliadača nesmie ďalší pokus v tom istom vlákne skončiť chybou asyncio slučky."""
    import dataclasses
    from routermon.collector.drivers import PlaywrightDriver

    bad = dataclasses.replace(cfg, browser_executable="/nonexistent/browser")
    d = PlaywrightDriver(bad, timeout_ms=5000)
    errs = []
    for _ in range(2):
        try:
            d._launch()
        except Exception as e:  # noqa: BLE001
            errs.append(str(e))
    assert len(errs) == 2 and not any("asyncio" in e for e in errs)
