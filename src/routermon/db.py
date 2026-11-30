"""SQLite úložisko."""
from __future__ import annotations

import re

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

from .config import Config

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, display_name TEXT NOT NULL DEFAULT '',
  pw_hash TEXT NOT NULL, role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  email TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, last_login TEXT);
CREATE TABLE IF NOT EXISTS routers (
  id INTEGER PRIMARY KEY, aet TEXT UNIQUE NOT NULL, label TEXT NOT NULL DEFAULT '',
  base_url TEXT NOT NULL DEFAULT '', username TEXT NOT NULL DEFAULT '', password_enc TEXT NOT NULL DEFAULT '',
  interval_min INTEGER NOT NULL DEFAULT 2, stuck_hours REAL NOT NULL DEFAULT 4,
  enabled INTEGER NOT NULL DEFAULT 1, last_ok_at TEXT, last_try_at TEXT, last_error TEXT,
  fail_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS user_scopes (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  router_id INTEGER NOT NULL REFERENCES routers(id) ON DELETE CASCADE, site TEXT);
CREATE TABLE IF NOT EXISTS transfers (
  id INTEGER PRIMARY KEY, router_id INTEGER NOT NULL REFERENCES routers(id) ON DELETE CASCADE,
  source TEXT NOT NULL, direction TEXT NOT NULL, party TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL, ended_at TEXT, completed INTEGER, patient_name TEXT,
  study_uid TEXT NOT NULL DEFAULT '', modalities TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
  series INTEGER, images INTEGER, size_bytes INTEGER, uniq TEXT UNIQUE NOT NULL);
CREATE INDEX IF NOT EXISTS ix_tr_router ON transfers(router_id, direction, started_at);
CREATE TABLE IF NOT EXISTS fc_snapshots (
  id INTEGER PRIMARY KEY, router_id INTEGER NOT NULL REFERENCES routers(id) ON DELETE CASCADE,
  ts TEXT NOT NULL, dest TEXT NOT NULL, dest_name TEXT NOT NULL DEFAULT '', studies INTEGER,
  size_bytes INTEGER, created_at TEXT, max_attempts INTEGER, to_send INTEGER);
CREATE INDEX IF NOT EXISTS ix_fc_router ON fc_snapshots(router_id, ts);
CREATE TABLE IF NOT EXISTS log_events (
  id INTEGER PRIMARY KEY, router_id INTEGER NOT NULL REFERENCES routers(id) ON DELETE CASCADE,
  ts TEXT NOT NULL, level TEXT NOT NULL, source TEXT NOT NULL DEFAULT '', message TEXT NOT NULL,
  dest TEXT, reason TEXT, uniq TEXT UNIQUE NOT NULL);
CREATE INDEX IF NOT EXISTS ix_log_router ON log_events(router_id, ts);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY, router_id INTEGER NOT NULL REFERENCES routers(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, key TEXT NOT NULL, severity TEXT NOT NULL DEFAULT 'warn', message TEXT NOT NULL,
  first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, resolved_at TEXT, notified_at TEXT);
CREATE TABLE IF NOT EXISTS user_alert_notified (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, alert_id INTEGER NOT NULL REFERENCES alerts(id) ON DELETE CASCADE,
  notified_at TEXT NOT NULL, PRIMARY KEY(user_id, alert_id));
CREATE TABLE IF NOT EXISTS api_tokens (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL, role TEXT NOT NULL,
  created_at TEXT NOT NULL, last_used TEXT, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
"""


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# Pomocné objekty (SR, PR, DOC, XC) sú súčasťou štúdie MR a neposielajú sa samostatne - do štatistík sa nepočítajú.
AUX_MODALITIES = frozenset({"SR", "PR", "DOC", "XC"})


def aux_only(mods) -> int:
    toks = [t for t in re.split(r"[\\,;/\s]+", (mods or "").upper()) if t]
    return 1 if toks and all(t in AUX_MODALITIES for t in toks) else 0


def fold_text(s) -> str:
    """Male pismena bez diakritiky - na vyhladavanie (Kovac = Kováč)."""
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", (s or "").casefold()) if not unicodedata.combining(ch))


class Database:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.cfg.ensure_dirs()
        conn = sqlite3.connect(self.cfg.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.create_function("fold", 1, fold_text, deterministic=True)
        conn.create_function("aux_only", 1, aux_only, deterministic=True)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init(self) -> None:
        with self.connect() as c:
            c.executescript(SCHEMA)
            c.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('schema_version',?)", (str(SCHEMA_VERSION),))


def audit(conn: sqlite3.Connection, actor: str, action: str, detail: str = "") -> None:
    conn.execute("INSERT INTO audit(ts,actor,action,detail) VALUES(?,?,?,?)", (now_str(), actor, action, detail))


def get_setting(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
