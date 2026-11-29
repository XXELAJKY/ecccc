"""Príkazový riadok: inicializácia, účty, certifikát, ručný zber, ukážkové dáta."""
from __future__ import annotations

import argparse
import sys

from . import certs
from .collector.service import collect_router
from .config import load_config, save_config
from .db import Database, now_str
from .security import Vault, generate_password, hash_password, password_problem


def cmd_init(a, cfg):
    cfg.ensure_dirs()
    if a.hostname:
        cfg.hostname = a.hostname
    if a.port:
        cfg.port = a.port
    if a.bind:
        cfg.bind = a.bind
    save_config(cfg)
    Database(cfg).init()
    Vault(cfg)
    if not certs.has_cert(cfg):
        certs.generate_self_signed(cfg, cfg.hostname)
    print("Inicializované:", cfg.data_dir)


def cmd_admin(a, cfg):
    db = Database(cfg)
    db.init()
    pw = a.password or generate_password()
    prob = password_problem(pw)
    if prob:
        sys.exit(prob)
    with db.connect() as c:
        row = c.execute("SELECT id FROM users WHERE lower(username)=lower(?)", (a.username,)).fetchone()
        if row:
            c.execute("UPDATE users SET pw_hash=?, role='admin', active=1 WHERE id=?", (hash_password(pw), row["id"]))
        else:
            c.execute("INSERT INTO users(username,display_name,pw_hash,role,created_at) VALUES(?,?,?,'admin',?)", (a.username, a.username, hash_password(pw), now_str()))
    print(f"ADMIN_USER={a.username}")
    print(f"ADMIN_PASSWORD={pw}")


def cmd_cert(a, cfg):
    certs.generate_self_signed(cfg, a.hostname or cfg.hostname)
    print("Certifikát vygenerovaný:", cfg.cert_dir)


def cmd_collect(a, cfg):
    db = Database(cfg)
    vault = Vault(cfg)
    with db.connect() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM routers WHERE enabled=1")]
    for rid in ids:
        print(rid, collect_router(db, cfg, vault, rid))


def cmd_demo(a, cfg):
    from .demo import seed_demo
    db = Database(cfg)
    db.init()
    pw = a.password or generate_password()
    seed_demo(db, cfg, Vault(cfg), pw)
    print("Demo používatelia: admin, laborant, marketing, ekonom, lekar, recepcia; heslo:", pw)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="routermon")
    ap.add_argument("--config", help="cesta ku config.json")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init"); p.add_argument("--hostname"); p.add_argument("--port", type=int); p.add_argument("--bind"); p.set_defaults(f=cmd_init)
    p = sub.add_parser("admin"); p.add_argument("--username", default="admin"); p.add_argument("--password"); p.set_defaults(f=cmd_admin)
    p = sub.add_parser("cert"); p.add_argument("--hostname"); p.set_defaults(f=cmd_cert)
    p = sub.add_parser("collect"); p.set_defaults(f=cmd_collect)
    p = sub.add_parser("demo"); p.add_argument("--password"); p.set_defaults(f=cmd_demo)
    a = ap.parse_args(argv)
    a.f(a, load_config(a.config))


if __name__ == "__main__":
    main()
