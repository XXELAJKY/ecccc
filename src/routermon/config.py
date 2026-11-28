"""Konfigurácia aplikácie.

Skutočné hodnoty (adresy, porty, hostname) sa ukladajú len lokálne do config.json
mimo repozitára. V repozitári je iba config.example.json so zástupnými hodnotami.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path


def default_config_path() -> Path:
    env = os.environ.get("ROUTERMON_CONFIG")
    if env:
        return Path(env)
    program_data = os.environ.get("ProgramData")
    if program_data:
        return Path(program_data) / "RouterMonitor" / "config.json"
    return Path("config.local.json")


@dataclass
class Config:
    data_dir: str = "./data"
    bind: str = "0.0.0.0"
    port: int = 8448
    hostname: str = "localhost"
    # Ukladať mená pacientov do databázy (zobrazenie riadi rola). Rodné číslo sa neukladá nikdy.
    store_patient_names: bool = True
    session_hours: int = 12
    driver: str = "playwright"  # playwright | fixture
    fixture_path: str = ""
    browsers_path: str = ""
    browser_executable: str = ""   # vlastný prehliadač (napr. Edge/Chrome), ak sa Chromium nedá stiahnuť
    browser_channel: str = ""      # "msedge" alebo "chrome" (hľadá nainštalovaný prehliadač)
    browser_args: list = field(default_factory=list)
    browser_timeout_ms: int = 45000
    retention_days: int = 400
    # Ako sa tabuľky routera mapujú na smer prenosu. Treba overiť po prvom zbere.
    source_to_direction: dict = field(
        default_factory=lambda: {"history": "recv", "received": "sent", "sent": "sent"}
    )
    path: str = ""

    @property
    def data(self) -> Path:
        return Path(self.data_dir)

    @property
    def db_path(self) -> Path:
        return self.data / "routermon.db"

    @property
    def cert_dir(self) -> Path:
        return self.data / "certs"

    @property
    def log_dir(self) -> Path:
        return self.data / "logs"

    @property
    def key_file(self) -> Path:
        return self.data / "secret.key"

    def ensure_dirs(self) -> None:
        for d in (self.data, self.cert_dir, self.log_dir):
            d.mkdir(parents=True, exist_ok=True)


def load_config(path: str | os.PathLike | None = None) -> Config:
    p = Path(path) if path else default_config_path()
    cfg = Config()
    if p.exists():
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
        for k, v in raw.items():
            if k in Config.__dataclass_fields__ and k != "path":
                setattr(cfg, k, v)
    cfg.path = str(p)
    if not Path(cfg.data_dir).is_absolute():
        cfg.data_dir = str((p.parent / cfg.data_dir).resolve())
    return cfg


def save_config(cfg: Config) -> None:
    d = asdict(cfg)
    d.pop("path", None)
    Path(cfg.path).parent.mkdir(parents=True, exist_ok=True)
    Path(cfg.path).write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
