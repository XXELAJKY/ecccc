"""Zber údajov: uloženie snímky, vyhodnotenie upozornení, plánovač."""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta

from ..config import Config
from ..db import Database, now_str
from ..security import Vault
from . import parse
from .drivers import Snapshot, make_driver

log = logging.getLogger("routermon.collector")
FAIL_ALERT_AFTER = 3


def store_snapshot(conn: sqlite3.Connection, router_id: int, snap: Snapshot, cfg: Config, now: datetime) -> dict:
    stats = {"transfers": 0, "fc": 0, "log": 0}
    ts = now.strftime("%Y-%m-%d %H:%M:%S")
    for source, grid in snap.grids.items():
        if not grid:
            continue
        direction = cfg.source_to_direction.get(source, "recv")
        for cells in grid["rows"]:
            t = parse.make_transfer(source, direction, parse.normalize_row(grid["headers"], cells), cfg.store_patient_names)
            if not t:
                continue
            cur = conn.execute(
                """INSERT OR IGNORE INTO transfers(router_id,source,direction,party,started_at,ended_at,completed,
                   patient_name,study_uid,modalities,description,series,images,size_bytes,uniq)
                   VALUES(:router_id,:source,:direction,:party,:started_at,:ended_at,:completed,:patient_name,
                   :study_uid,:modalities,:description,:series,:images,:size_bytes,:uniq)""",
                {**t, "router_id": router_id},
            )
            stats["transfers"] += cur.rowcount
    # Forward cache: čerstvá snímka celého stavu
    if snap.fwcache is not None:
        for cells in snap.fwcache["rows"]:
            r = parse.normalize_row(snap.fwcache["headers"], cells)
            if not r.get("dest"):
                continue
            items = snap.fw_items.get(r["dest"])
            attempts = to_send = None
            if items:
                vals = [parse.normalize_row(items["headers"], c) for c in items["rows"]]
                a = [parse.parse_int(v.get("attempts")) or 0 for v in vals]
                attempts = max(a) if a else None
                to_send = sum(parse.parse_int(v.get("to_send")) or 0 for v in vals)
            conn.execute(
                """INSERT INTO fc_snapshots(router_id,ts,dest,dest_name,studies,size_bytes,created_at,max_attempts,to_send)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (router_id, ts, r["dest"], r.get("dest_name", ""), parse.parse_int(r.get("studies")),
                 parse.parse_size(r.get("size")), parse.parse_dt(r.get("created")), attempts, to_send),
            )
            stats["fc"] += 1
        # prázdny stav je tiež snímka: zapíše sa marker, aby sa vyriešené zásielky dali rozpoznať
        if not snap.fwcache["rows"]:
            conn.execute("INSERT INTO fc_snapshots(router_id,ts,dest,studies) VALUES(?,?,'',0)", (router_id, ts))
    for e in parse.parse_log(snap.log_text):
        cur = conn.execute(
            "INSERT OR IGNORE INTO log_events(router_id,ts,level,source,message,dest,reason,uniq) VALUES(?,?,?,?,?,?,?,?)",
            (router_id, e["ts"], e["level"], e["source"], e["message"][:500], e["dest"], e["reason"], e["uniq"]),
        )
        stats["log"] += cur.rowcount
    return stats


def latest_fc(conn: sqlite3.Connection, router_id: int) -> list[sqlite3.Row]:
    row = conn.execute("SELECT MAX(ts) AS ts FROM fc_snapshots WHERE router_id=?", (router_id,)).fetchone()
    if not row or not row["ts"]:
        return []
    return conn.execute(
        "SELECT * FROM fc_snapshots WHERE router_id=? AND ts=? AND dest<>'' ORDER BY created_at", (router_id, row["ts"])
    ).fetchall()


def _upsert_alert(conn, router_id, kind, key, severity, message, now: str) -> None:
    row = conn.execute(
        "SELECT id FROM alerts WHERE router_id=? AND kind=? AND key=? AND resolved_at IS NULL", (router_id, kind, key)
    ).fetchone()
    if row:
        conn.execute("UPDATE alerts SET last_seen=?, message=?, severity=? WHERE id=?", (now, message, severity, row["id"]))
    else:
        conn.execute(
            "INSERT INTO alerts(router_id,kind,key,severity,message,first_seen,last_seen) VALUES(?,?,?,?,?,?,?)",
            (router_id, kind, key, severity, message, now, now),
        )


def _resolve(conn, router_id, kind, keep: set[str], now: str) -> None:
    for a in conn.execute("SELECT id,key FROM alerts WHERE router_id=? AND kind=? AND resolved_at IS NULL", (router_id, kind)).fetchall():
        if a["key"] not in keep:
            conn.execute("UPDATE alerts SET resolved_at=? WHERE id=?", (now, a["id"]))


def age_text(hours: float) -> str:
    if hours < 1:
        return f"{int(hours * 60)} min"
    if hours < 48:
        return f"{hours:.0f} h"
    return f"{hours / 24:.0f} dní"


def evaluate_alerts(conn: sqlite3.Connection, router: sqlite3.Row, now: datetime) -> None:
    now_s = now.strftime("%Y-%m-%d %H:%M:%S")
    keep: set[str] = set()
    for fc in latest_fc(conn, router["id"]):
        if not fc["created_at"]:
            continue
        hours = (now - datetime.strptime(fc["created_at"], "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600
        if hours < router["stuck_hours"]:
            continue
        keep.add(fc["dest"])
        ev = conn.execute(
            "SELECT reason FROM log_events WHERE router_id=? AND dest=? AND reason IS NOT NULL ORDER BY ts DESC LIMIT 1",
            (router["id"], fc["dest"]),
        ).fetchone()
        why = parse.reason_text(ev["reason"]) if ev else ""
        msg = f"{fc['dest']}: {fc['studies'] or 0} štúdií čaká {age_text(hours)}"
        if fc["max_attempts"]:
            msg += f", {fc['max_attempts']} pokusov"
        if why:
            msg += f". {why}"
        _upsert_alert(conn, router["id"], "stuck", fc["dest"], "error" if hours >= 24 else "warn", msg, now_s)
    _resolve(conn, router["id"], "stuck", keep, now_s)


def collect_router(db: Database, cfg: Config, vault: Vault, router_id: int, driver=None) -> str:
    """Jeden zber pre router. Vráti textový výsledok; chyby ukladá do routers.last_error."""
    driver = driver or make_driver(cfg)
    now = datetime.now()
    with db.connect() as c:
        router = c.execute("SELECT * FROM routers WHERE id=?", (router_id,)).fetchone()
        if not router:
            return "router neexistuje"
        c.execute("UPDATE routers SET last_try_at=? WHERE id=?", (now_str(), router_id))
    password = vault.decrypt(router["password_enc"])
    try:
        snap = driver.fetch(dict(router), password)
    except Exception as e:  # noqa: BLE001 - chyby zberu sa len zaznamenajú
        msg = str(e)[:300]
        with db.connect() as c:
            c.execute("UPDATE routers SET last_error=?, fail_count=fail_count+1 WHERE id=?", (msg, router_id))
            r = c.execute("SELECT * FROM routers WHERE id=?", (router_id,)).fetchone()
            if r["fail_count"] >= FAIL_ALERT_AFTER:
                _upsert_alert(c, router_id, "router_down", "router", "error",
                              f"ePACS router {r['aet']} je nedostupný alebo prihlásenie zlyháva: {msg}", now_str())
        log.warning("Zber %s zlyhal: %s", router["aet"], msg)
        return f"chyba: {msg}"
    with db.connect() as c:
        stats = store_snapshot(c, router_id, snap, cfg, now)
        if getattr(snap, "diag", None):
            import json
            diag = {**snap.diag, "at": now_str(), "stored": stats}
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (f"diag_{router_id}", json.dumps(diag, ensure_ascii=False)))
        c.execute("UPDATE routers SET last_ok_at=?, last_error=NULL, fail_count=0 WHERE id=?", (now_str(), router_id))
        _resolve(c, router_id, "router_down", set(), now_str())
        evaluate_alerts(c, c.execute("SELECT * FROM routers WHERE id=?", (router_id,)).fetchone(), now)
    return f"ok: {stats}"


def prune(db: Database, cfg: Config) -> None:
    cutoff = (datetime.now() - timedelta(days=cfg.retention_days)).strftime("%Y-%m-%d %H:%M:%S")
    with db.connect() as c:
        c.execute("DELETE FROM transfers WHERE started_at < ?", (cutoff,))
        c.execute("DELETE FROM log_events WHERE ts < ?", (cutoff,))
        c.execute("DELETE FROM fc_snapshots WHERE ts < ?", ((datetime.now() - timedelta(days=60)).strftime("%Y-%m-%d %H:%M:%S"),))
        c.execute("DELETE FROM audit WHERE ts < ?", (cutoff,))


class CollectorThread(threading.Thread):
    """Na pozadí volá zber pre každý zapnutý router podľa jeho intervalu a posiela e-maily."""

    def __init__(self, db: Database, cfg: Config, vault: Vault):
        super().__init__(daemon=True, name="collector")
        self.db, self.cfg, self.vault = db, cfg, vault
        self.stop_event = threading.Event()
        self._last_prune = 0.0

    def run(self) -> None:
        from .. import mailer

        while not self.stop_event.is_set():
            try:
                with self.db.connect() as c:
                    routers = c.execute("SELECT id, interval_min, last_try_at FROM routers WHERE enabled=1").fetchall()
                for r in routers:
                    last = datetime.strptime(r["last_try_at"], "%Y-%m-%d %H:%M:%S") if r["last_try_at"] else None
                    if not last or (datetime.now() - last).total_seconds() >= r["interval_min"] * 60:
                        collect_router(self.db, self.cfg, self.vault, r["id"])
                with self.db.connect() as c:
                    mailer.process(c, self.vault, datetime.now())
                if time.time() - self._last_prune > 86400:
                    prune(self.db, self.cfg)
                    self._last_prune = time.time()
            except Exception:  # noqa: BLE001
                log.exception("Chyba v slučke zberu")
            self.stop_event.wait(20)
