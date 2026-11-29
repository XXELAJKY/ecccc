"""Heslá, relácie, šifrovanie tajomstiev, roly a oprávnenia."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.fernet import Fernet

from .config import Config

ROLES = ("admin", "laborant", "lekar", "marketing", "ekonom", "recepcia")
ROLE_LABELS = {
    "admin": "Admin", "laborant": "Laborant", "lekar": "Lekár", "marketing": "Marketing",
    "ekonom": "Ekonóm", "recepcia": "Recepcia",
}
# stats = prehľad, transfers = zoznam prenosov, names = mená pacientov, volume = objemy dát,
# fwcache = Forward cache, logs = logy, mail = e-mailové upozornenia, export = API/RSS, manage = správa
PERMS = {
    "admin": {"stats", "transfers", "names", "volume", "fwcache", "logs", "mail", "export", "manage"},
    "laborant": {"stats", "transfers", "names", "volume", "fwcache", "logs", "mail"},
    "marketing": {"stats", "transfers", "export"},
    "ekonom": {"stats", "transfers", "volume", "export"},
    "lekar": {"stats", "transfers", "names"},
    "recepcia": {"stats", "transfers", "names"},
}
ALL_PERMS = ("stats", "transfers", "names", "volume", "fwcache", "logs", "mail", "export", "manage")
# roly, ktoré vidia len pridelené pracoviská (predvolene); upraviteľné v správe
DEFAULT_SCOPED = frozenset({"recepcia", "lekar"})


def default_role_config() -> dict[str, dict]:
    return {r: {"perms": set(PERMS[r]), "scoped": r in DEFAULT_SCOPED} for r in ROLES}


def load_role_config(conn) -> dict[str, dict]:
    """Predvolené oprávnenia roly prepísané nastavením z DB (kľúč role_config). Admin je vždy plný a bez obmedzenia."""
    import json
    cfg = default_role_config()
    row = conn.execute("SELECT value FROM settings WHERE key='role_config'").fetchone()
    if row:
        try:
            saved = json.loads(row[0])
        except ValueError:
            saved = {}
        for r, v in saved.items():
            if r in cfg and r != "admin" and isinstance(v, dict):
                cfg[r]["perms"] = {x for x in v.get("perms", []) if x in ALL_PERMS and x != "manage"} | (cfg[r]["perms"] & {"manage"})
                cfg[r]["scoped"] = bool(v.get("scoped", cfg[r]["scoped"]))
    cfg["admin"] = {"perms": set(ALL_PERMS), "scoped": False}
    return cfg


def save_role_config(conn, cfg: dict[str, dict]) -> None:
    import json
    out = {r: {"perms": sorted(v["perms"]), "scoped": bool(v["scoped"])} for r, v in cfg.items() if r != "admin"}
    conn.execute("INSERT INTO settings(key,value) VALUES('role_config',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(out),))
MIN_PASSWORD = 12


# ---- heslá ---------------------------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    n, r, p = 2**14, 8, 1
    dk = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return "scrypt$%d$%d$%d$%s$%s" % (n, r, p, base64.b64encode(salt).decode(), base64.b64encode(dk).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, dk = stored.split("$")
        if scheme != "scrypt":
            return False
        calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(calc, base64.b64decode(dk))
    except Exception:
        return False


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"Heslo musí mať aspoň {MIN_PASSWORD} znakov."
    return None


def generate_password() -> str:
    return secrets.token_urlsafe(15)


# ---- tajomstvá na disku ---------------------------------------------------------------------
class Vault:
    """Šifrovanie hesiel routerov a SMTP (Fernet, kľúč v data_dir/secret.key)."""

    def __init__(self, cfg: Config):
        cfg.ensure_dirs()
        kf = Path(cfg.key_file)
        if not kf.exists():
            kf.write_bytes(Fernet.generate_key() + b"\n" + base64.urlsafe_b64encode(os.urandom(32)))
            try:
                os.chmod(kf, 0o600)
            except OSError:
                pass
        lines = kf.read_bytes().split(b"\n")
        self._fernet = Fernet(lines[0].strip())
        self.session_key = lines[1].strip() if len(lines) > 1 and lines[1].strip() else lines[0].strip()

    def encrypt(self, text: str) -> str:
        return self._fernet.encrypt(text.encode()).decode() if text else ""

    def decrypt(self, token: str) -> str:
        return self._fernet.decrypt(token.encode()).decode() if token else ""


# ---- relácie --------------------------------------------------------------------------------
def sign_session(key: bytes, payload: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    sig = hmac.new(key, body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def read_session(key: bytes, token: str) -> dict | None:
    try:
        body, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(sig, hmac.new(key, body.encode(), hashlib.sha256).hexdigest()):
            return None
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if data.get("exp", 0) < time.time():
            return None
        return data
    except Exception:
        return None


# ---- API tokeny -----------------------------------------------------------------------------
def new_api_token() -> tuple[str, str]:
    raw = "rm_" + secrets.token_urlsafe(32)
    return raw, hash_token(raw)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


# ---- oprávnenia -----------------------------------------------------------------------------
@dataclass
class Principal:
    name: str
    role: str
    user_id: int | None = None
    scopes: list[tuple[int, str | None]] = field(default_factory=list)  # (router_id, site|None)
    via_token: bool = False
    perms: set | None = None          # z DB (load_role_config); None = predvolené
    scoped_flag: bool | None = None

    def can(self, perm: str) -> bool:
        p = self.perms if self.perms is not None else PERMS.get(self.role, set())
        return perm in p

    @property
    def scoped(self) -> bool:
        if self.via_token:
            return False
        return self.scoped_flag if self.scoped_flag is not None else self.role in DEFAULT_SCOPED

    def router_ids(self, all_ids: list[int]) -> list[int]:
        if not self.scoped:
            return all_ids
        allowed = {r for r, _ in self.scopes}
        return [i for i in all_ids if i in allowed]

    def site_filter(self, router_id: int) -> list[str] | None:
        """None = bez obmedzenia pracovísk; zoznam = povolené pracoviská (prázdny = nič)."""
        if not self.scoped:
            return None
        sites = [s for r, s in self.scopes if r == router_id]
        if any(s is None or s == "" for s in sites):
            return None
        return [s for s in sites if s]
