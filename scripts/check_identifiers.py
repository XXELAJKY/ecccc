#!/usr/bin/env python3
"""Skontroluje sledovane subory, ci neobsahuju zakazane identifikatory (nazvy pracovisk, domeny, skutocne IP...).

Zoznam zakazanych vyrazov sa NEUKLADA v repozitari (repo je verejne). Hlada sa v tomto poradi:
  1. premenna prostredia ROUTERMON_DENYLIST (cesta k suboru),
  2. denylist.local.txt v koreni repozitara (je v .gitignore),
  3. ~/.config/routermon-denylist.txt
Format: jeden vyraz na riadok (bez ohladu na velkost pismen), riadky zacinajuce # sa ignoruju.
Pouzitie: python scripts/check_identifiers.py [--all]   (bez --all kontroluje iba staged subory)
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_SUFFIX = {".png", ".jpg", ".ico", ".woff", ".woff2", ".pfx", ".db"}


def find_denylist() -> Path | None:
    for p in (os.environ.get("ROUTERMON_DENYLIST"), ROOT / "denylist.local.txt", Path.home() / ".config" / "routermon-denylist.txt"):
        if p and Path(p).is_file():
            return Path(p)
    return None


def files(all_files: bool) -> list[str]:
    cmd = ["git", "ls-files"] if all_files else ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"]
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [l for l in out.splitlines() if l]


def main() -> int:
    dl = find_denylist()
    if not dl:
        print("VAROVANIE: zoznam zakazanych vyrazov sa nenasiel - kontrola identifikatorov sa preskakuje.\n"
              "  Vytvorte denylist.local.txt alebo nastavte ROUTERMON_DENYLIST.", file=sys.stderr)
        return 0 if os.environ.get("ROUTERMON_ALLOW_NO_DENYLIST") else 1
    terms = [t.strip() for t in dl.read_text(encoding="utf-8").splitlines() if t.strip() and not t.startswith("#")]
    pats = [re.compile(re.escape(t), re.I) for t in terms]
    bad = 0
    for rel in files("--all" in sys.argv):
        p = ROOT / rel
        if p.suffix.lower() in SKIP_SUFFIX or not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for pat, term in zip(pats, terms):
            m = pat.search(text) or pat.search(rel)
            if m:
                line = text.count("\n", 0, m.start()) + 1 if pat.search(text) else 0
                print(f"ZAKAZANY VYRAZ v {rel}:{line}  ({len(term)} znakov, riadok {terms.index(term) + 1} v zozname)")
                bad += 1
    if bad:
        print(f"\nNalezov: {bad}. Nahradte neutralnymi hodnotami (router-a, site-1.example, 10.0.0.x).", file=sys.stderr)
        return 1
    print("Kontrola identifikatorov: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
