"""Ovládače na čítanie routera. Všetky sú výhradne na čítanie: nič nemažú ani neodosielajú znova."""
from __future__ import annotations

import logging

import json
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Config


log = logging.getLogger("routermon.collector")


@dataclass
class Snapshot:
    grids: dict = field(default_factory=dict)  # history/received/sent -> {"headers": [...], "rows": [[...]]}
    fwcache: dict | None = None  # {"headers": [...], "rows": [[...]]}
    fw_items: dict = field(default_factory=dict)  # dest -> {"headers": [...], "rows": [[...]]}
    log_text: str = ""
    diag: dict = field(default_factory=dict)  # diagnostika (len hlavičky a počty, žiadne údaje o pacientoch)


class DriverError(RuntimeError):
    pass


# JavaScript spustený v stránke routera. Hľadá viditeľné tabuľky SmartClient (table.listTable),
# páruje ich s hlavičkami a prejde posúvanie, aby sa načítali aj riadky mimo okna.
EXTRACT_JS = r"""
async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const txt = e => (e.innerText || '').replace(/ /g, ' ').trim();
  const visible = e => e && e.offsetParent !== null && e.getBoundingClientRect().width > 0;
  const tables = [...document.querySelectorAll('table.listTable')].filter(visible);
  const out = [];
  for (const t of tables) {
    let heads = [];
    let el = t;
    for (let i = 0; i < 14 && el; i++) {
      el = el.parentElement;
      if (!el) break;
      const hb = [...el.querySelectorAll('.headerButton, .headerButtonSelected, .headerButtonOver')].filter(visible);
      if (hb.length) { heads = hb.map(txt); break; }
    }
    let sc = t.parentElement;
    while (sc && !(sc.scrollHeight > sc.clientHeight + 2 && /(auto|scroll)/.test(getComputedStyle(sc).overflowY))) sc = sc.parentElement;
    const seen = new Set();
    const rows = [];
    const grab = () => {
      let added = 0;
      for (const tr of t.rows) {
        const tds = [...tr.cells];
        if (!tds.length || tds.every(td => td.className === 'recordEditorCell')) continue;
        const cells = tds.map(txt);
        const key = cells.join('\u0001');
        if (!seen.has(key)) { seen.add(key); rows.push(cells); added++; }
      }
      return added;
    };
    grab();
    if (sc) {
      let guard = 0;
      while (guard++ < 1500) {
        const before = sc.scrollTop;
        sc.scrollTop = before + Math.max(50, sc.clientHeight * 0.5);
        await sleep(120);
        const added = grab();
        if (sc.scrollTop === before && added === 0) break;
      }
      sc.scrollTop = 0;
    }
    out.push({headers: heads, rows});
  }
  return out;
}
"""


class FixtureDriver:
    """Načíta snímku z JSON súboru (vývoj a testy, bez routera)."""

    def __init__(self, path: str):
        self.path = Path(path)

    def fetch(self, router: dict, password: str) -> Snapshot:
        if not self.path.exists():
            raise DriverError(f"Fixture {self.path} neexistuje")
        d = json.loads(self.path.read_text(encoding="utf-8"))
        return Snapshot(grids=d.get("grids", {}), fwcache=d.get("fwcache"), fw_items=d.get("fw_items", {}),
                        log_text=d.get("log_text", ""))

    def check_login(self, router: dict, password: str) -> str:
        return "Fixture: pripojenie nie je potrebné"


def _in_fresh_thread(fn, *args):
    """Playwright Sync API nesmie bežať vo vlákne, kde už beží asyncio slučka; každý beh preto dostane nové vlákno."""
    import threading

    box: dict = {}

    def run():
        try:
            box["v"] = fn(*args)
        except BaseException as e:  # noqa: BLE001
            box["e"] = e

    t = threading.Thread(target=run, name="playwright-run", daemon=True)
    t.start()
    t.join()
    if "e" in box:
        raise box["e"]
    return box["v"]


class PlaywrightDriver:
    """Prihlási sa do webu routera v headless Chromium a prečíta tabuľky zobrazené na stránke."""

    TAB_HISTORY = "History of transfers"
    TAB_FW = "Forward Cache"
    TAB_LOG = "Log Files"

    def __init__(self, cfg: Config, timeout_ms: int = 45000):
        self.cfg = cfg
        self.timeout_ms = timeout_ms

    def _launch(self):
        from playwright.sync_api import sync_playwright  # import až pri použití

        if self.cfg.browsers_path:
            import os
            os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", self.cfg.browsers_path)
        pw = sync_playwright().start()
        browser = None
        try:
            kw: dict = {"headless": True}
            if self.cfg.browser_executable:
                kw["executable_path"] = self.cfg.browser_executable
            elif self.cfg.browser_channel:
                kw["channel"] = self.cfg.browser_channel
            if self.cfg.browser_args:
                kw["args"] = list(self.cfg.browser_args)
            browser = pw.chromium.launch(**kw)
            ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1700, "height": 1100})
            page = ctx.new_page()
            page.set_default_timeout(self.timeout_ms)
        except BaseException:
            # Bez zastavenia ostáva v tomto vlákne bežať slučka Playwrightu a každý ďalší zber
            # skončí chybou "Playwright Sync API inside the asyncio loop".
            try:
                if browser:
                    browser.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                pw.stop()
            except Exception:  # noqa: BLE001
                pass
            raise
        return pw, browser, page

    USER_INPUT = ("input:visible:not([type=password]):not([type=hidden]):not([type=checkbox]):not([type=radio])"
                  ":not([type=submit]):not([type=button]):not([type=image])")

    def _describe_inputs(self, page) -> str:
        try:
            items = page.evaluate("""() => Array.from(document.querySelectorAll('input,button,iframe')).slice(0, 12).map(e =>
                e.tagName.toLowerCase() + '[type=' + (e.getAttribute('type') || '') + ',name=' + (e.getAttribute('name') || '')
                + ',id=' + (e.id || '') + ',visible=' + !!(e.offsetWidth || e.offsetHeight) + ']')""")
            return "; ".join(items) or "bez poli"
        except Exception:  # noqa: BLE001
            return "?"

    def _login(self, page, router: dict, password: str) -> None:
        page.goto(router["base_url"], wait_until="domcontentloaded")
        try:
            page.wait_for_selector("input[type=password]")
            page.locator(self.USER_INPUT).first.fill(router["username"], timeout=min(self.timeout_ms, 15000))
        except Exception as e:
            raise DriverError("Prihlasovaciu stranku ePACS routera sa nepodarilo vyplnit (nenasiel som pole pre meno/heslo). "
                              f"Na stranke su: {self._describe_inputs(page)}") from e
        page.fill("input[type=password]", password)
        btn = page.get_by_role("button", name="Login")
        if btn.count():
            btn.first.click()
        else:
            page.keyboard.press("Enter")
        try:
            page.get_by_text(self.TAB_HISTORY, exact=True).first.wait_for()
        except Exception as e:
            raise DriverError("Prihlásenie zlyhalo alebo sa stránka nenačítala (skontroluj login a adresu).") from e

    def _click_text(self, page, text: str) -> bool:
        """Klikne na viditelny prvok s presnym textom. SmartClient ma texty aj v skrytych/orezanych kopiach tabulky,
        preto sa nevyberie slepo prvy vyskyt. Vrati False, ak sa kliknut nepodarilo (zber potom pokracuje)."""
        loc = page.get_by_text(text, exact=True)
        try:
            cands = [loc.nth(i) for i in range(min(loc.count(), 20))]
        except Exception:  # noqa: BLE001
            return False
        vis = []
        for c in cands:
            try:
                if c.is_visible():
                    vis.append(c)
            except Exception:  # noqa: BLE001
                pass
        for c in vis or cands:
            try:
                c.scroll_into_view_if_needed(timeout=3000)
                c.click(timeout=5000)
                return True
            except Exception:  # noqa: BLE001
                pass
            try:
                c.click(timeout=3000, force=True)
                return True
            except Exception:  # noqa: BLE001
                pass
            try:
                for ev in ("mousedown", "mouseup", "click"):
                    c.dispatch_event(ev, timeout=3000)
                return True
            except Exception:  # noqa: BLE001
                pass
        return False

    def _tab_labels(self, page) -> list:
        try:
            return page.evaluate("""() => Array.from(document.querySelectorAll('.headerButton, .tabTitle, [role=tab]')).map(e => (e.innerText || '').trim()).filter(Boolean).slice(0, 30)""")
        except Exception:  # noqa: BLE001
            return []

    def _open_tab(self, page, label: str) -> None:
        page.get_by_text(label, exact=True).first.click()
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        page.wait_for_timeout(900)

    def check_login(self, router: dict, password: str) -> str:
        return _in_fresh_thread(self._check_login, router, password)

    def _check_login(self, router: dict, password: str) -> str:
        pw, browser, page = self._launch()
        try:
            self._login(page, router, password)
            return "Prihlásenie je v poriadku"
        finally:
            browser.close()
            pw.stop()

    def fetch(self, router: dict, password: str) -> Snapshot:
        return _in_fresh_thread(self._fetch, router, password)

    def _fetch(self, router: dict, password: str) -> Snapshot:
        pw, browser, page = self._launch()
        snap = Snapshot()
        try:
            self._login(page, router, password)
            from .parse import classify_grids

            self._open_tab(page, self.TAB_HISTORY)
            raw = page.evaluate(EXTRACT_JS)
            snap.diag["tabs"] = self._tab_labels(page)
            snap.diag["history_grids"] = [{"headers": g["headers"], "rows": len(g["rows"])} for g in raw]
            log.info("Tabulky na zalozke historia: %s", snap.diag["history_grids"])
            snap.grids = classify_grids(raw)
            log.info("Rozpoznane: %s", {k: (len(v["rows"]) if v else None) for k, v in snap.grids.items()})

            self._open_tab(page, self.TAB_FW)
            grids = page.evaluate(EXTRACT_JS)
            snap.diag["fw_grids"] = [{"headers": g["headers"], "rows": len(g["rows"])} for g in grids]
            log.info("Tabulky na zalozke Forward Cache: %s", snap.diag["fw_grids"])
            from .parse import pick_best

            dest_grid = pick_best(grids, lambda hs: any(h == "destination" for h in hs))
            snap.fwcache = dest_grid
            if dest_grid:
                hs = [h.strip().lower() for h in dest_grid["headers"]]
                di = next(i for i, h in enumerate(hs) if "destination" in h)
                for row in dest_grid["rows"]:
                    dest = row[di] if di < len(row) else ""
                    if not dest:
                        continue
                    if not self._click_text(page, dest):  # výber riadku, nič sa nemení
                        snap.diag.setdefault("fw_click_failed", []).append(dest)
                        log.warning("Forward Cache: cieľ %s sa nepodarilo otvoriť, preskakujem detail zásielok", dest)
                        continue
                    page.wait_for_timeout(900)
                    items = page.evaluate(EXTRACT_JS)
                    study = pick_best(items, lambda hs: "send attempts" in hs)
                    if study:
                        snap.fw_items[dest] = study

            self._open_tab(page, self.TAB_LOG)
            snap.log_text = page.evaluate("() => document.body.innerText")
            snap.diag["log_chars"] = len(snap.log_text)
            from .parse import _LOG_HEAD

            lines = snap.log_text.splitlines()
            snap.diag["log_lines"] = len(lines)
            snap.diag["log_lines_parsable"] = sum(1 for ln in lines if _LOG_HEAD.match(ln))
            # tvar prvých riadkov s ocislovanymi znakmi (bez obsahu), aby sa dal upravit rozpoznavac logu
            snap.diag["log_shape"] = [__import__("re").sub(r"[A-Za-z]", "a", __import__("re").sub(r"\d", "9", ln))[:70] for ln in lines[:6]]
            return snap
        finally:
            browser.close()
            pw.stop()


def make_driver(cfg: Config):
    if cfg.driver == "fixture":
        return FixtureDriver(cfg.fixture_path)
    if cfg.driver == "playwright":
        return PlaywrightDriver(cfg, timeout_ms=cfg.browser_timeout_ms)
    raise DriverError(f"Neznámy ovládač: {cfg.driver}")
