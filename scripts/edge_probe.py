"""Diagnostika: spustí Edge/Chrome cez Playwright s viacerými variantmi prepínačov a vypíše, ktoré fungujú."""
import json
import sys

from playwright.sync_api import sync_playwright

exe = sys.argv[1]
variants = {
    "predvolene": {},
    "no-sandbox": {"args": ["--no-sandbox"]},
    "no-sandbox+disable-gpu": {"args": ["--no-sandbox", "--disable-gpu"]},
    "headless-old": {"args": ["--headless=old", "--no-sandbox", "--disable-gpu"]},
    "ignore_default_args": {"ignore_default_args": ["--headless"], "args": ["--headless=new", "--no-sandbox", "--disable-gpu"]},
}
res = {}
with sync_playwright() as p:
    for name, kw in variants.items():
        try:
            b = p.chromium.launch(executable_path=exe, headless=True, timeout=30000, **kw)
            pg = b.new_page()
            pg.goto("data:text/html,<title>ok</title>hello")
            res[name] = "OK " + pg.title()
            b.close()
        except Exception as e:  # noqa: BLE001
            res[name] = "CHYBA " + str(e).replace("\n", " ")[:600]
print(json.dumps(res, indent=1, ensure_ascii=False))
