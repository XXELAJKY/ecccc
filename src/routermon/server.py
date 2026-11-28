"""Spustenie HTTPS servera a zberu na pozadí."""
from __future__ import annotations

import logging
import logging.handlers

import uvicorn

from . import certs
from .collector.service import CollectorThread
from .config import load_config
from .web.app import create_app


def setup_logging(log_dir) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(log_dir / "app.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)
    root.addHandler(logging.StreamHandler())


def main() -> None:
    cfg = load_config()
    cfg.ensure_dirs()
    setup_logging(cfg.log_dir)
    if not certs.has_cert(cfg):
        certs.generate_self_signed(cfg, cfg.hostname)
    app = create_app(cfg)
    CollectorThread(app.state.db, cfg, app.state.vault).start()
    logging.getLogger("routermon").info("Štart na %s:%s (HTTPS)", cfg.bind, cfg.port)
    uvicorn.run(
        app, host=cfg.bind, port=cfg.port, log_config=None,
        ssl_certfile=str(cfg.cert_dir / certs.CERT_NAME), ssl_keyfile=str(cfg.cert_dir / certs.KEY_NAME),
        server_header=False,
    )


if __name__ == "__main__":
    main()
