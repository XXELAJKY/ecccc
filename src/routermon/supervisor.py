"""Dohliadač: spúšťa server a po pláne (kód 3, napr. po výmene certifikátu) alebo páde ho znova spustí.

Plánovaná úloha vo Windows spúšťa práve tento modul.
"""
from __future__ import annotations

import signal
import subprocess
import sys
import time

RESTART_CODE = 3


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
