"""Dohliadač: spúšťa server a po pláne (kód 3, napr. po výmene certifikátu) alebo páde ho znova spustí.

Plánovaná úloha vo Windows spúšťa práve tento modul.
"""
from __future__ import annotations

import logging
import signal
import subprocess
import sys
import time

RESTART_CODE = 3
FW_RULE = "Router Monitor (HTTPS)"
log = logging.getLogger("routermon.supervisor")


def ensure_firewall(port: int) -> None:
    """Windows: pravidlo firewallu zosuladi s aktualnym portom (po zmene portu z webu). Inde nerobi nic."""
    if sys.platform != "win32":
        return
    try:
        subprocess.run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={FW_RULE}"], capture_output=True, timeout=30)
        r = subprocess.run(
            ["netsh", "advfirewall", "firewall", "add", "rule", f"name={FW_RULE}", "dir=in", "action=allow", "protocol=TCP",
             f"localport={port}", "profile=any", "remoteip=any"], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            log.warning("Firewall pravidlo sa nepodarilo nastavit: %s", (r.stdout or r.stderr).strip())
    except Exception as e:  # noqa: BLE001
        log.warning("Firewall pravidlo sa nepodarilo nastavit: %s", e)


def main() -> int:
    child: subprocess.Popen | None = None
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True
        if child and child.poll() is None:
            child.terminate()

    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)

    fast_fails = 0
    while not stopping:
        started = time.time()
        try:
            from .config import load_config
            ensure_firewall(load_config().port)
        except Exception as e:  # noqa: BLE001
            log.warning("Kontrola firewallu preskocena: %s", e)
        child = subprocess.Popen([sys.executable, "-m", "routermon.server"])
        code = child.wait()
        if stopping:
            break
        if code == RESTART_CODE:
            fast_fails = 0
            time.sleep(1)
            continue
        fast_fails = fast_fails + 1 if time.time() - started < 30 else 0
        time.sleep(min(60, 3 * (fast_fails + 1)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
