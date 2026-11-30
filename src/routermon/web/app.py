"""Webová aplikácia (FastAPI): prehľad, detail routera, správa, API a RSS."""
from __future__ import annotations

import json
import re
import hmac
import os
import secrets
import threading
import time
from datetime import datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import __version__, certs, mailer, stats
from ..collector.service import age_text, collect_router, latest_fc
from ..collector.drivers import make_driver
from ..config import Config, save_config
from ..db import Database, audit, get_setting, now_str, set_setting
from .. import i18n
from ..security import (ALL_PERMS, PERMS, DEFAULT_SCOPED, default_role_config, load_role_config, save_role_config, ROLE_LABELS, ROLES, Principal, Vault, generate_password, hash_password, hash_token,
                        new_api_token, password_problem, read_session, sign_session, verify_password)

BASE = Path(__file__).parent
DUMMY_HASH = hash_password("dummy-password-for-timing")


class LoginRequired(Exception):
    def __init__(self, next_url: str = "/"):
        self.next_url = next_url


def create_app(cfg: Config, restart_hook=None) -> FastAPI:
    db = Database(cfg)
    db.init()
    vault = Vault(cfg)
    templates = Jinja2Templates(directory=str(BASE / "templates"))
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, title="ePACS Monitor", version=__version__)
    app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")
    key = vault.session_key
    throttle: dict[str, list[float]] = {}
    restart = restart_hook or (lambda: threading.Timer(1.5, lambda: os._exit(3)).start())

    # ---- pomocné ---------------------------------------------------------------------------
    def session_of(request: Request) -> dict | None:
        tok = request.cookies.get("rm_session")
        return read_session(key, tok) if tok else None

    def principal_from_user(conn, user_id: int) -> Principal | None:
        u = conn.execute("SELECT * FROM users WHERE id=? AND active=1", (user_id,)).fetchone()
        if not u:
            return None
        scopes = [(s["router_id"], s["site"]) for s in conn.execute("SELECT router_id,site FROM user_scopes WHERE user_id=?", (u["id"],))]
        rc = load_role_config(conn).get(u["role"])
        return Principal(name=u["display_name"] or u["username"], role=u["role"], user_id=u["id"], scopes=scopes,
                         perms=rc["perms"] if rc else None, scoped_flag=rc["scoped"] if rc else None)

    def principal_from_token(conn, raw: str) -> Principal | None:
        row = conn.execute("SELECT * FROM api_tokens WHERE token_hash=? AND revoked=0", (hash_token(raw),)).fetchone()
        if not row:
            return None
        conn.execute("UPDATE api_tokens SET last_used=? WHERE id=?", (now_str(), row["id"]))
        rc = load_role_config(conn).get(row["role"])
        return Principal(name=f"token:{row['name']}", role=row["role"], via_token=True, perms=rc["perms"] if rc else None)

    def identify(request: Request, allow_query_token: bool = False) -> Principal | None:
        with db.connect() as c:
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                return principal_from_token(c, auth[7:].strip())
            if allow_query_token and request.query_params.get("token"):
                return principal_from_token(c, request.query_params["token"])
            s = session_of(request)
            return principal_from_user(c, s["u"]) if s else None

    def need(request: Request, perm: str | None = None, html: bool = True) -> Principal:
        p = identify(request, allow_query_token=request.url.path.startswith("/rss/"))
        if not p:
            if html:
                raise LoginRequired(request.url.path + (("?" + request.url.query) if request.url.query else ""))
            raise HTTPException(401, "Vyžaduje sa prihlásenie alebo token.")
        if perm and not p.can(perm):
            raise HTTPException(403, "Na túto akciu nemáte oprávnenie.")
        return p

    def check_csrf(request: Request, token: str) -> None:
        s = session_of(request)
        if not s or not hmac.compare_digest(str(s.get("csrf", "")), token or ""):
            raise HTTPException(403, "Neplatný bezpečnostný token formulára, obnov stránku.")

    def lang_of(request: Request, p: Principal | None = None) -> str:
        """Jazyk rozhrania: voľba používateľa > cookie (prihlasovacia stránka) > predvolený jazyk servera."""
        with db.connect() as c:
            if p and p.user_id:
                v = get_setting(c, f"lang_user_{p.user_id}")
                if v:
                    return i18n.norm_lang(v)
            ck = request.cookies.get("rm_lang")
            if ck in i18n.LANGS:
                return ck
            return i18n.norm_lang(get_setting(c, "ui_lang"))

    def render(request: Request, name: str, p: Principal | None, status: int = 200, **ctx):
        s = session_of(request) or {}
        nav, alert_count = [], 0
        if p:
            with db.connect() as c:
                nav = [{"aet": r["aet"], "label": (r["label"] or "").strip(), "ok": not r["fail_count"]} for r in stats.visible_routers(c, p)]
                if p.can("fwcache"):
                    alert_count = c.execute("SELECT COUNT(*) n FROM alerts WHERE resolved_at IS NULL").fetchone()["n"]
                    bad = {a["aet"] for a in c.execute("SELECT r.aet FROM alerts a JOIN routers r ON r.id=a.router_id WHERE a.resolved_at IS NULL")}
                    for n in nav:
                        n["ok"] = n["ok"] and n["aet"] not in bad
        base = dict(p=p, csrf=s.get("csrf", ""), nav=nav, alert_count=alert_count, version=__version__, role_labels=ROLE_LABELS,
                    msg=request.query_params.get("msg"), err=request.query_params.get("err"), year=datetime.now().year)
        lang = lang_of(request, p)
        base.update(lang=lang, langs=i18n.LANGS)
        body = templates.TemplateResponse(request, name, {**base, **ctx}, status_code=status).body.decode("utf-8")
        return HTMLResponse(i18n.translate_html(body, lang), status_code=status)

    def back(path: str, msg: str | None = None, err: str | None = None) -> RedirectResponse:
        q = f"msg={quote(msg)}" if msg else f"err={quote(err)}" if err else ""
        sep = "&" if "?" in path else "?"
        return RedirectResponse(path + (sep + q if q else ""), status_code=303)

    def get_router(conn, aet: str, p: Principal):
        r = conn.execute("SELECT * FROM routers WHERE aet=?", (aet,)).fetchone()
        if not r or r["id"] not in p.router_ids([r["id"]]):
            raise HTTPException(404, "ePACS router sa nenašiel.")
        return r

    # ---- chyby a hlavičky ------------------------------------------------------------------
    @app.exception_handler(LoginRequired)
    async def _login_required(request: Request, exc: LoginRequired):
        return RedirectResponse("/login?next=" + quote(exc.next_url), status_code=303)

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException):
        if request.url.path.startswith(("/api/", "/rss/")) or "application/json" in request.headers.get("accept", ""):
            return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
        return render(request, "error.html", identify(request), status=exc.status_code, code=exc.status_code, detail=exc.detail)

    @app.middleware("http")
    async def _headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Strict-Transport-Security"] = "max-age=31536000"
        resp.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "version": __version__}

    # ---- prihlásenie -----------------------------------------------------------------------
    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request, next: str = "/"):
        return render(request, "login.html", None, next=next)

    @app.post("/login")
    def login(request: Request, username: str = Form(...), password: str = Form(...), next: str = Form("/")):
        ip = request.client.host if request.client else "?"
        k = f"{ip}|{username.lower()}"
        now = time.time()
        throttle[k] = [t for t in throttle.get(k, []) if now - t < 600]
        if len(throttle[k]) >= 5:
            return render(request, "login.html", None, status=429, next=next, error="Príliš veľa pokusov. Skús znova o 10 minút.")
        with db.connect() as c:
            u = c.execute("SELECT * FROM users WHERE lower(username)=lower(?) AND active=1", (username,)).fetchone()
            ok = verify_password(password, u["pw_hash"] if u else DUMMY_HASH) and u is not None
            if not ok:
                throttle[k].append(now)
                audit(c, username[:60], "login_failed", ip)
                return render(request, "login.html", None, status=401, next=next, error="Nesprávne meno alebo heslo.")
            c.execute("UPDATE users SET last_login=? WHERE id=?", (now_str(), u["id"]))
            audit(c, u["username"], "login", ip)
        throttle.pop(k, None)
        target = next if next.startswith("/") and not next.startswith("//") else "/"
        resp = RedirectResponse(target, status_code=303)
        payload = {"u": u["id"], "exp": now + cfg.session_hours * 3600, "csrf": secrets.token_urlsafe(24)}
        resp.set_cookie("rm_session", sign_session(key, payload), httponly=True, secure=True, samesite="lax", max_age=cfg.session_hours * 3600)
        return resp

    @app.post("/logout")
    def logout(request: Request, csrf: str = Form("")):
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie("rm_session")
        return resp

    # ---- prehľad a detail ------------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, p: str = "today"):
        pr = need(request, "stats")
        with db.connect() as c:
            data = stats.overview(c, pr, p, datetime.now())
        return render(request, "overview.html", pr, active="overview", d=data, show_volume=pr.can("volume"))

    @app.get("/export/stats.csv")
    def export_stats_csv(request: Request, p: str = "7d", date_from: str = "", date_to: str = "", by: list[str] = Query(default=[]),
                         dir: str = "all", router: str = ""):
        pr = need(request, "export")
        now = datetime.now()
        try:
            if date_from or date_to:
                d1 = datetime.strptime(date_from or date_to, "%Y-%m-%d")
                d2 = datetime.strptime(date_to or date_from, "%Y-%m-%d") + timedelta(days=1)
                if d2 <= d1 or (d2 - d1).days > 800:
                    raise ValueError
                start, end = d1, d2
            else:
                start, end = stats.period_bounds(p if p in stats.PERIODS else "7d", now)
        except ValueError:
            raise HTTPException(400, "Neplatné obdobie.")
        group = {x for x in by if x in ("day", "org", "mod")} or {"day"}
        dir = dir if dir in ("recv", "sent") else "all"
        lang = lang_of(request)
        with db.connect() as c:
            if router and router not in {r["aet"] for r in stats.visible_routers(c, pr)}:
                raise HTTPException(404, "ePACS router sa nenašiel.")
            rows = stats.export_stats(c, pr, start, end, group, dir, router)
            audit(c, pr.name, "export_stats", f"{start:%Y-%m-%d}..{(end - timedelta(days=1)):%Y-%m-%d} {','.join(sorted(group))} {dir}")
        H = {"sk": ("ePACS router", "Smer", "Deň", "Organizácia", "Modalita", "Štúdií", "Obrazov", "Objem (MB)"),
             "cs": ("ePACS router", "Směr", "Den", "Organizace", "Modalita", "Studií", "Obrazů", "Objem (MB)"),
             "en": ("ePACS router", "Direction", "Day", "Organization", "Modality", "Studies", "Images", "Volume (MB)")}[lang]
        DIR = {"sk": {"recv": "prijaté", "sent": "odoslané"}, "cs": {"recv": "přijaté", "sent": "odeslané"}, "en": {"recv": "received", "sent": "sent"}}[lang]
        show_volume = pr.can("volume")
        cols = [0, 1] + [i for i, k in ((2, "day"), (3, "org"), (4, "mod")) if k in group] + [5, 6] + ([7] if show_volume else [])

        def cell(v) -> str:
            t = str(v)
            if t[:1] in ("=", "+", "-", "@", "\t", "\r"):
                t = "'" + t  # ochrana pred vkladanim vzorcov v tabulkovom kalkulatore
            return '"' + t.replace('"', '""') + '"'
        lines = [";".join(cell(H[i]) for i in cols)]
        for r in rows:
            full = [r["router"], DIR[r["direction"]], r["day"], r["org"], r["mod"], r["studies"], r["images"],
                    "" if r["size_bytes"] is None else str(round(r["size_bytes"] / 1048576, 1)).replace(".", ",")]
            lines.append(";".join(cell(full[i]) for i in cols))
        name = f"epacs-statistiky-{start:%Y%m%d}-{(end - timedelta(days=1)):%Y%m%d}.csv"
        return Response("\ufeff" + "\r\n".join(lines) + "\r\n", media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/routers/{aet}", response_class=HTMLResponse)
    def router_detail(request: Request, aet: str, tab: str = "recv", p: str = "today", page: int = 1, q: str = "", dir: str = "recv"):
        pr = need(request, "transfers")
        dir = dir if dir in ("recv", "sent") else "recv"
        p = p if p in stats.PERIODS else "today"
        if tab in ("fc", "log") and not pr.can("fwcache"):
            tab = "recv"
        if tab not in ("recv", "sent", "senders", "fc", "log"):
            tab = "recv"
        with db.connect() as c:
            r = get_router(c, aet, pr)
            ov = stats.overview(c, pr, p, datetime.now())
            card = next((x for x in ov["routers"] if x["aet"] == aet), None)
            extra: dict = {}
            if tab in ("recv", "sent"):
                extra["t"] = stats.transfer_list(c, pr, r["id"], tab, p, page, q=q)
            elif tab == "senders":
                extra["sd"] = stats.sender_stats(c, pr, r["id"], dir, p)
            elif tab == "fc":
                rows = []
                for f in latest_fc(c, r["id"]):
                    hours = (datetime.now() - datetime.strptime(f["created_at"], "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600 if f["created_at"] else 0
                    ev = c.execute("SELECT reason FROM log_events WHERE router_id=? AND dest=? AND reason IS NOT NULL ORDER BY ts DESC LIMIT 1", (r["id"], f["dest"])).fetchone()
                    from ..collector.parse import reason_text
                    rows.append({"dest": f["dest"], "name": f["dest_name"], "since": f["created_at"] or "", "age": age_text(hours),
                                 "bad": hours >= r["stuck_hours"], "size": stats.fmt_bytes(f["size_bytes"]), "n": f["studies"],
                                 "tries": f["max_attempts"] if f["max_attempts"] is not None else "—", "why": reason_text(ev["reason"]) if ev else ""})
                extra["fc"] = rows
            else:
                extra["logs"] = [dict(x) for x in c.execute("SELECT ts,level,source,message,dest,reason FROM log_events WHERE router_id=? ORDER BY ts DESC LIMIT 200", (r["id"],))]
            fc_count = len(latest_fc(c, r["id"])) if pr.can("fwcache") else 0
        return render(request, "router.html", pr, active="router:" + aet, r=dict(r), card=card, tab=tab, period=p, periods=stats.PERIODS, q=" ".join(q.split())[:80], dir=dir,
                      fc_count=fc_count, show_volume=pr.can("volume"), **extra)

    PERM_ROWS = [("stats", "Prehľad štatistík"), ("transfers", "Detail ePACS routera a zoznam prenosov"), ("names", "Mená pacientov"),
                 ("volume", "Objemy dát"), ("fwcache", "Forward cache"), ("logs", "Logy ePACS routera"), ("mail", "E-mailové upozornenia"),
                 ("export", "API, RSS a export štatistík"), ("manage", "Správa (používatelia, nastavenia)")]

    def about_qr_path() -> Path:
        for ext in ("png", "jpg", "gif", "webp"):
            f = cfg.data / "branding" / f"about-qr.{ext}"
            if f.exists():
                return f
        return cfg.data / "branding" / "about-qr.png"

    def image_ext(raw: bytes) -> str | None:
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            return "png"
        if raw.startswith(b"\xff\xd8\xff"):
            return "jpg"
        if raw[:6] in (b"GIF87a", b"GIF89a"):
            return "gif"
        if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            return "webp"
        return None

    TECH = ["Python", "FastAPI", "Uvicorn", "Jinja2", "SQLite", "Playwright", "cryptography", "Inno Setup", "GitHub Actions", "Claude (Anthropic)"]

    @app.get("/about", response_class=HTMLResponse)
    def about_page(request: Request):
        pr = need(request)
        with db.connect() as c:
            url, text = get_setting(c, "about_link_url") or "", get_setting(c, "about_link_text") or ""
        qr = about_qr_path().stat().st_mtime_ns if about_qr_path().exists() else ""
        return render(request, "about.html", pr, active="about", tech=TECH, link_url=url, link_text=text, qr=qr)

    @app.get("/about/qr")
    def about_qr(request: Request):
        need(request)
        f = about_qr_path()
        if not f.exists():
            raise HTTPException(404)
        kind = "image/png" if f.suffix == ".png" else "image/jpeg" if f.suffix == ".jpg" else "image/gif" if f.suffix == ".gif" else "image/webp"
        return Response(f.read_bytes(), media_type=kind, headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/admin/about")
    async def about_save(request: Request, csrf: str = Form(""), link_text: str = Form(""), link_url: str = Form(""),
                         qr_file: UploadFile = File(None), qr_clear: str = Form("")):
        pr = need(request, "manage")
        check_csrf(request, csrf)
        link_url = link_url.strip()
        if link_url and not link_url.startswith(("https://", "http://")):
            return back("/admin/settings?s=server", err="Odkaz musí začínať https:// alebo http://.")
        for old in cfg.data.glob("branding/about-qr.*"):
            if qr_clear or (qr_file is not None and qr_file.filename):
                old.unlink(missing_ok=True)
        if qr_file is not None and qr_file.filename:
            raw = await qr_file.read()
            ext = image_ext(raw)
            if not ext or len(raw) > 500_000:
                return back("/admin/settings?s=server", err="QR kód musí byť obrázok PNG, JPG, GIF alebo WebP do 500 kB.")
            (cfg.data / "branding").mkdir(parents=True, exist_ok=True)
            (cfg.data / "branding" / f"about-qr.{ext}").write_bytes(raw)
        with db.connect() as c:
            set_setting(c, "about_link_url", link_url)
            set_setting(c, "about_link_text", link_text.strip()[:120])
            audit(c, pr.name, "about_save", link_url[:80])
        return back("/admin/settings?s=server", msg="Stránka O aplikácii bola uložená.")

    @app.get("/support", response_class=HTMLResponse)
    def support_page(request: Request):
        pr = need(request)
        return render(request, "support.html", pr, active="support")

    @app.get("/lang/{code}")
    def set_lang(request: Request, code: str):
        if code not in i18n.LANGS:
            raise HTTPException(404)
        p = identify(request)
        if p and p.user_id:
            with db.connect() as c:
                set_setting(c, f"lang_user_{p.user_id}", code)
        ref = request.headers.get("referer", "")
        target = ref if ref.startswith(str(request.base_url)) else "/"
        resp = RedirectResponse(target, status_code=303)
        resp.set_cookie("rm_lang", code, max_age=365 * 86400, httponly=True, secure=True, samesite="lax")
        return resp

    @app.post("/admin/language")
    async def language_save(request: Request):
        pr = need(request, "manage")
        form = await request.form()
        check_csrf(request, str(form.get("csrf", "")))
        ui, ml = i18n.norm_lang(str(form.get("ui_lang", ""))), i18n.norm_lang(str(form.get("mail_lang", "")))
        with db.connect() as c:
            set_setting(c, "ui_lang", ui)
            set_setting(c, "mail_lang", ml)
            audit(c, pr.name, "language_save", f"ui={ui} mail={ml}")
        return back("/admin/settings?s=server", msg="Jazyk bol uložený.")

    # ---- správa používateľov ---------------------------------------------------------------
    @app.get("/admin/users", response_class=HTMLResponse)
    def users_page(request: Request):
        pr = need(request, "manage")
        with db.connect() as c:
            users = []
            for u in c.execute("SELECT * FROM users ORDER BY username"):
                sc = c.execute("SELECT s.router_id, s.site, r.aet FROM user_scopes s JOIN routers r ON r.id=s.router_id WHERE s.user_id=?", (u["id"],)).fetchall()
                users.append({**dict(u), "scopes": {s["router_id"]: [] for s in sc}, "scope_rows": [dict(s) for s in sc],
                              "lang": get_setting(c, f"lang_user_{u['id']}") or "", "mail": mailer.user_mail_prefs(c, u["id"])})
                for s in sc:
                    users[-1]["scopes"][s["router_id"]].append(s["site"] or "")
            routers = [dict(r) for r in c.execute("SELECT id,aet FROM routers ORDER BY aet")]
            rcfg = load_role_config(c)
        return render(request, "users.html", pr, active="users", users=users, routers=routers, roles=ROLES, rcfg=rcfg,
                      perm_rows=PERM_ROWS, scoped_roles=[r for r in ROLES if rcfg[r]["scoped"]])

    @app.post("/admin/roles")
    async def roles_save(request: Request):
        pr = need(request, "manage")
        form = await request.form()
        check_csrf(request, str(form.get("csrf", "")))
        with db.connect() as c:
            if form.get("reset"):
                c.execute("DELETE FROM settings WHERE key='role_config'")
                audit(c, pr.name, "roles_reset", "predvolené oprávnenia")
                return back("/admin/users", msg="Oprávnenia rolí boli vrátené na predvolené.")
            cfg = default_role_config()
            for r in ROLES:
                if r == "admin":
                    continue
                cfg[r]["perms"] = {k for k, _ in PERM_ROWS if k != "manage" and form.get(f"p_{r}_{k}")}
                cfg[r]["scoped"] = bool(form.get(f"sc_{r}"))
            save_role_config(c, cfg)
            audit(c, pr.name, "roles_update", ", ".join(f"{r}:{len(cfg[r]['perms'])}{'*' if cfg[r]['scoped'] else ''}" for r in ROLES if r != "admin"))
        return back("/admin/users", msg="Oprávnenia rolí boli uložené.")

    def save_user_lang(c, uid: int, form) -> None:
        code = str(form.get("lang", ""))
        if code in i18n.LANGS:
            set_setting(c, f"lang_user_{uid}", code)
        else:  # prázdne = predvolený jazyk servera
            c.execute("DELETE FROM settings WHERE key=?", (f"lang_user_{uid}",))

    def save_user_mail(c, uid: int, form) -> str:
        prefs = {k: bool(form.get(f"um_{k}")) for k in mailer.PREF_KEYS}
        if any(prefs.values()):
            row = c.execute("SELECT email FROM users WHERE id=?", (uid,)).fetchone()
            if not row or "@" not in (row["email"] or ""):
                prefs = {k: False for k in prefs}
                set_setting(c, f"usermail_{uid}", json.dumps(prefs))
                return "Osobné e-maily sa nezapli: používateľ nemá vyplnený e-mail."
        set_setting(c, f"usermail_{uid}", json.dumps(prefs))
        return ""

    def save_scopes(c, uid: int, form) -> None:
        c.execute("DELETE FROM user_scopes WHERE user_id=?", (uid,))
        for r in c.execute("SELECT id FROM routers").fetchall():
            if form.get(f"r_{r['id']}"):
                sites = [x.strip() for x in str(form.get(f"s_{r['id']}", "")).split(",") if x.strip()]
                for site in sites or [None]:
                    c.execute("INSERT INTO user_scopes(user_id,router_id,site) VALUES(?,?,?)", (uid, r["id"], site))

    @app.post("/admin/users/create")
    async def user_create(request: Request):
        pr = need(request, "manage")
        form = await request.form()
        check_csrf(request, str(form.get("csrf", "")))
        username, display_name, email = (str(form.get(k, "")).strip() for k in ("username", "display_name", "email"))
        role, password = str(form.get("role", "")), str(form.get("password", ""))
        if not username or role not in ROLES:
            return back("/admin/users", err="Vyplň meno a vyber platnú rolu.")
        prob = password_problem(password)
        if prob:
            return back("/admin/users", err=prob)
        with db.connect() as c:
            if c.execute("SELECT 1 FROM users WHERE lower(username)=lower(?)", (username,)).fetchone():
                return back("/admin/users", err="Používateľ s týmto menom už existuje.")
            cur = c.execute("INSERT INTO users(username,display_name,pw_hash,role,email,created_at) VALUES(?,?,?,?,?,?)",
                            (username, display_name, hash_password(password), role, email, now_str()))
            save_scopes(c, cur.lastrowid, form)
            save_user_lang(c, cur.lastrowid, form)
            warn = save_user_mail(c, cur.lastrowid, form)
            audit(c, pr.name, "user_create", f"{username} ({role})")
        return back("/admin/users", err=warn) if warn else back("/admin/users", msg="Používateľ bol vytvorený.")

    @app.post("/admin/users/{uid}/update")
    async def user_update(request: Request, uid: int):
        pr = need(request, "manage")
        form = await request.form()
        check_csrf(request, str(form.get("csrf", "")))
        role = str(form.get("role", ""))
        if role not in ROLES:
            return back("/admin/users", err="Neplatná rola.")
        pw = str(form.get("password", ""))
        with db.connect() as c:
            u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
            if not u:
                raise HTTPException(404)
            active = 1 if form.get("active") else 0
            if u["id"] == pr.user_id and (not active or role != "admin"):
                return back("/admin/users", err="Nemôžeš si odobrať vlastný prístup ani rolu admin.")
            c.execute("UPDATE users SET display_name=?, email=?, role=?, active=? WHERE id=?",
                      (str(form.get("display_name", "")).strip(), str(form.get("email", "")).strip(), role, active, uid))
            if pw:
                prob = password_problem(pw)
                if prob:
                    return back("/admin/users", err=prob)
                c.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(pw), uid))
            save_scopes(c, uid, form)
            save_user_lang(c, uid, form)
            warn = save_user_mail(c, uid, form)
            audit(c, pr.name, "user_update", f"{u['username']} -> {role}")
        return back("/admin/users", err=warn) if warn else back("/admin/users", msg="Zmeny boli uložené.")

    # ---- nastavenia ------------------------------------------------------------------------
    @app.get("/admin/settings", response_class=HTMLResponse)
    def settings_page(request: Request, s: str = "routers", new_token: str = ""):
        pr = need(request, "manage")
        with db.connect() as c:
            routers = [dict(r) for r in c.execute("SELECT * FROM routers ORDER BY aet")]
            for r in routers:
                r.pop("password_enc", None)
                d = c.execute("SELECT value FROM settings WHERE key=?", (f"diag_{r['id']}",)).fetchone()
                r["diag"] = json.dumps(json.loads(d["value"]), ensure_ascii=False, indent=1) if d else ""
            smtp = mailer.load_settings(c)
            smtp_view = {**smtp, "has_password": bool(smtp["password_enc"]), "recipients_txt": ", ".join(smtp["recipients"]),
                         "ca_desc": mailer.parse_ca(smtp["ca_pem"].encode())[1] if smtp.get("ca_pem") else ""}
            smtp_view.pop("password_enc")
            tokens = [dict(t) for t in c.execute("SELECT id,name,role,created_at,last_used,revoked FROM api_tokens ORDER BY id DESC")]
            smtp_err = c.execute("SELECT value FROM settings WHERE key='smtp_last_error'").fetchone()
            about = {"url": get_setting(c, "about_link_url") or "", "text": get_setting(c, "about_link_text") or ""}
            ui_lang = i18n.norm_lang(get_setting(c, "ui_lang"))
            mail_lang = i18n.norm_lang(get_setting(c, "mail_lang") or get_setting(c, "ui_lang"))
        return render(request, "settings.html", pr, active="settings", s=s, routers=routers, base_url=f"https://{cfg.hostname}:{cfg.port}", smtp=smtp_view, tokens=tokens,
                      cert=certs.describe(cfg), cfg=cfg, token_roles=[r for r in ROLES if r not in DEFAULT_SCOPED], new_token=new_token,
                      smtp_err=smtp_err["value"] if smtp_err else "", weekdays=stats.WEEKDAYS,
                      ui_lang=ui_lang, mail_lang=mail_lang, about=about, has_qr=about_qr_path().exists())

    @app.post("/admin/routers/save")
    async def router_save(request: Request):
        pr = need(request, "manage")
        f = await request.form()
        check_csrf(request, str(f.get("csrf", "")))
        aet = str(f.get("aet", "")).strip()
        if not aet or not str(f.get("base_url", "")).startswith(("http://", "https://")):
            return back("/admin/settings?s=routers", err="Vyplň AET a adresu webu ePACS routera (http:// alebo https://).")
        rid = str(f.get("id", ""))
        vals = (aet, str(f.get("label", "")).strip(), str(f.get("base_url", "")).strip(), str(f.get("username", "")).strip(),
                max(1, int(f.get("interval_min") or 2)), max(0.1, float(str(f.get("stuck_hours") or 4).replace(",", "."))), 1 if f.get("enabled") else 0)
        with db.connect() as c:
            if rid:
                c.execute("UPDATE routers SET aet=?,label=?,base_url=?,username=?,interval_min=?,stuck_hours=?,enabled=? WHERE id=?", (*vals, int(rid)))
                if f.get("password"):
                    c.execute("UPDATE routers SET password_enc=? WHERE id=?", (vault.encrypt(str(f["password"])), int(rid)))
            else:
                if c.execute("SELECT 1 FROM routers WHERE aet=?", (aet,)).fetchone():
                    return back("/admin/settings?s=routers", err="ePACS router s týmto AET už existuje.")
                c.execute("INSERT INTO routers(aet,label,base_url,username,interval_min,stuck_hours,enabled,password_enc,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                          (*vals, vault.encrypt(str(f.get("password", ""))), now_str()))
            audit(c, pr.name, "router_save", aet)
        return back("/admin/settings?s=routers", msg="ePACS router bol uložený.")

    @app.post("/admin/routers/{rid}/delete")
    def router_delete(request: Request, rid: int, csrf: str = Form("")):
        pr = need(request, "manage")
        check_csrf(request, csrf)
        with db.connect() as c:
            c.execute("DELETE FROM routers WHERE id=?", (rid,))
            audit(c, pr.name, "router_delete", str(rid))
        return back("/admin/settings?s=routers", msg="ePACS router bol odstránený aj s jeho údajmi.")

    @app.post("/admin/routers/{rid}/test")
    def router_test(request: Request, rid: int, csrf: str = Form("")):
        need(request, "manage")
        check_csrf(request, csrf)
        with db.connect() as c:
            r = c.execute("SELECT * FROM routers WHERE id=?", (rid,)).fetchone()
        if not r:
            raise HTTPException(404)
        try:
            res = make_driver(cfg).check_login(dict(r), vault.decrypt(r["password_enc"]))
            hint = " Zobrazená chyba zberu je z posledného zberu a zmizne až po úspešnom zbere – spusti „Spustiť zber teraz“." if r["last_error"] else ""
            return back("/admin/settings?s=routers", msg=f"{r['aet']}: {res}.{hint}"[:300])
        except Exception as e:  # noqa: BLE001
            return back("/admin/settings?s=routers", err=f"{r['aet']}: {str(e)[:200]}")

    @app.post("/admin/routers/{rid}/collect")
    def router_collect(request: Request, rid: int, csrf: str = Form("")):
        need(request, "manage")
        check_csrf(request, csrf)
        res = collect_router(db, cfg, vault, rid)
        return back("/admin/settings?s=routers", msg=f"Zber: {res}"[:200])

    @app.post("/admin/email/save")
    async def email_save(request: Request):
        pr = need(request, "manage")
        f = await request.form()
        check_csrf(request, str(f.get("csrf", "")))
        with db.connect() as c:
            s = mailer.load_settings(c)
            s.update(host=str(f.get("host", "")).strip(), port=int(f.get("port") or 465), security=str(f.get("security", "ssl")),
                     tls_verify=str(f.get("tls_verify", "system")) if f.get("tls_verify") in ("system", "ca", "none") else "system",
                     check_host=bool(f.get("check_host")), legacy_tls=bool(f.get("legacy_tls")),
                     user=str(f.get("user", "")).strip(), sender=str(f.get("sender", "")).strip(),
                     recipients=[x.strip() for x in str(f.get("recipients", "")).replace(";", ",").split(",") if x.strip()],
                     daily=bool(f.get("daily")), daily_time=str(f.get("daily_time") or "07:00"), weekly=bool(f.get("weekly")),
                     weekly_day=int(f.get("weekly_day") or 0), weekly_time=str(f.get("weekly_time") or "07:30"), monthly=bool(f.get("monthly")),
                     alert_stuck=bool(f.get("alert_stuck")), alert_down=bool(f.get("alert_down")), repeat_hours=max(1, int(f.get("repeat_hours") or 12)))
            if f.get("password"):
                s["password_enc"] = vault.encrypt(str(f["password"]))
            mailer.save_settings(c, s)
            audit(c, pr.name, "email_save", s["host"])
        return back("/admin/settings?s=email", msg="E-mailové nastavenia boli uložené.")

    @app.post("/admin/email/ca")
    async def email_ca(request: Request, csrf: str = Form(""), ca_file: UploadFile = File(None), clear: str = Form("")):
        pr = need(request, "manage")
        check_csrf(request, csrf)
        with db.connect() as c:
            s = mailer.load_settings(c)
            if clear:
                s["ca_pem"] = ""
                if s["tls_verify"] == "ca":
                    s["tls_verify"] = "system"
                msg = "Vlastná CA bola odstránená."
            else:
                try:
                    pem, desc = mailer.parse_ca(await ca_file.read() if ca_file else b"")
                except ValueError as e:
                    return back("/admin/settings?s=email", err=str(e))
                s["ca_pem"], s["tls_verify"] = pem, "ca"
                msg = f"CA nahraná a zapnutá: {desc[:120]}"
            mailer.save_settings(c, s)
            audit(c, pr.name, "email_ca", "clear" if clear else "upload")
        return back("/admin/settings?s=email", msg=msg)

    @app.post("/admin/email/test")
    def email_test(request: Request, csrf: str = Form("")):
        need(request, "manage")
        check_csrf(request, csrf)
        with db.connect() as c:
            s = mailer.load_settings(c)
            subject, text, html = mailer.build_summary(c, 1, datetime.now())
        try:
            mailer.send_mail(s, vault, "[TEST] " + subject, text, html)
            return back("/admin/settings?s=email", msg="Testovací e-mail bol odoslaný.")
        except Exception as e:  # noqa: BLE001
            return back("/admin/settings?s=email", err=f"Odoslanie zlyhalo: {str(e)[:200]}")

    @app.post("/admin/email/send-stats")
    def email_send_stats(request: Request, csrf: str = Form(""), days: int = Form(1), to: str = Form("")):
        pr = need(request, "manage")
        check_csrf(request, csrf)
        days = days if days in (1, 7, 30) else 1
        rcpt = [x.strip() for x in re.split(r"[,;\s]+", to) if x.strip()]
        if any("@" not in x or len(x) > 200 for x in rcpt):
            return back("/admin/settings?s=email", err="Neplatná e-mailová adresa príjemcu.")
        with db.connect() as c:
            s = mailer.load_settings(c)
            subject, text, html = mailer.build_summary(c, days, datetime.now())
            audit(c, pr.name, "email_send_stats", f"{days}d")
        try:
            mailer.send_mail(s, vault, subject, text, html, to=rcpt or None)
            return back("/admin/settings?s=email", msg="Štatistiky boli odoslané.")
        except Exception as e:  # noqa: BLE001
            return back("/admin/settings?s=email", err=f"Odoslanie zlyhalo: {str(e)[:200]}")

    @app.post("/admin/server/save")
    def server_save(request: Request, csrf: str = Form(""), hostname: str = Form(...), bind: str = Form(...), port: int = Form(...)):
        pr = need(request, "manage")
        check_csrf(request, csrf)
        if not (1 <= port <= 65535):
            return back("/admin/settings?s=server", err="Neplatný port.")
        cfg.hostname, cfg.bind, cfg.port = hostname.strip(), bind.strip(), port
        save_config(cfg)
        with db.connect() as c:
            audit(c, pr.name, "server_save", f"{bind}:{port}")
        return back("/admin/settings?s=server", msg="Uložené. Zmena sa prejaví po reštarte služby; pri novom porte uprav pravidlo firewallu (installer\\set-port.ps1).")

    @app.post("/admin/server/restart")
    def server_restart(request: Request, csrf: str = Form("")):
        pr = need(request, "manage")
        check_csrf(request, csrf)
        with db.connect() as c:
            audit(c, pr.name, "restart", "")
        restart()
        return back("/admin/settings?s=server", msg="Služba sa reštartuje, obnov stránku o niekoľko sekúnd.")

    @app.post("/admin/cert/upload")
    async def cert_upload(request: Request, csrf: str = Form(""), cert_file: UploadFile = File(...), key_file: UploadFile | None = File(None),
                          password: str = Form("")):
        pr = need(request, "manage")
        check_csrf(request, csrf)
        cert_bytes = await cert_file.read(1_000_000)
        key_bytes = (await key_file.read(1_000_000)) if key_file and key_file.filename else None
        try:
            info = certs.install_uploaded(cfg, cert_bytes, key_bytes or None, password or None)
        except certs.CertError as e:
            return back("/admin/settings?s=server", err=str(e))
        with db.connect() as c:
            audit(c, pr.name, "cert_upload", info.subject)
        restart()
        return back("/admin/settings?s=server", msg="Certifikát bol nainštalovaný. Služba sa reštartuje, obnov stránku.")

    @app.post("/admin/cert/revert")
    def cert_revert(request: Request, csrf: str = Form("")):
        pr = need(request, "manage")
        check_csrf(request, csrf)
        certs.revert_to_self_signed(cfg)
        with db.connect() as c:
            audit(c, pr.name, "cert_revert", "")
        restart()
        return back("/admin/settings?s=server", msg="Vrátený vlastnoručne podpísaný certifikát. Služba sa reštartuje.")

    @app.post("/admin/tokens/create", response_class=HTMLResponse)
    def token_create(request: Request, csrf: str = Form(""), name: str = Form(...), role: str = Form(...)):
        pr = need(request, "manage")
        check_csrf(request, csrf)
        if role not in ROLES or role in DEFAULT_SCOPED:
            return back("/admin/settings?s=api", err="Neplatná rola tokenu.")
        raw, h = new_api_token()
        with db.connect() as c:
            c.execute("INSERT INTO api_tokens(name,token_hash,role,created_at) VALUES(?,?,?,?)", (name.strip()[:60], h, role, now_str()))
            audit(c, pr.name, "token_create", name)
        return settings_page(request, s="api", new_token=raw)

    @app.post("/admin/tokens/{tid}/revoke")
    def token_revoke(request: Request, tid: int, csrf: str = Form("")):
        pr = need(request, "manage")
        check_csrf(request, csrf)
        with db.connect() as c:
            c.execute("UPDATE api_tokens SET revoked=1 WHERE id=?", (tid,))
            audit(c, pr.name, "token_revoke", str(tid))
        return back("/admin/settings?s=api", msg="Token bol zrušený.")

    # ---- API (JSON) ------------------------------------------------------------------------
    @app.get("/api/v1/me")
    def api_me(request: Request):
        p = need(request, html=False)
        return {"name": p.name, "role": p.role, "permissions": sorted(x for x in ALL_PERMS if p.can(x))}

    @app.get("/api/v1/routers")
    def api_routers(request: Request):
        p = need(request, "stats", html=False)
        with db.connect() as c:
            return [{"aet": r["aet"], "label": r["label"], "enabled": bool(r["enabled"]), "last_ok": r["last_ok_at"], "last_error": r["last_error"] if p.can("fwcache") else None}
                    for r in stats.visible_routers(c, p)]

    @app.get("/api/v1/routers/{aet}/stats")
    def api_stats(request: Request, aet: str, p: str = "7d"):
        pr = need(request, "stats", html=False)
        with db.connect() as c:
            r = get_router(c, aet, pr)
            ov = stats.overview(c, pr, p, datetime.now())
        card = next(x for x in ov["routers"] if x["id"] == r["id"])
        out = {"aet": aet, "period": ov["p"], "received": card["recv"], "sent": card["sent"], "series": [{k: s[k] for k in ("label", "recv", "sent")} for s in ov["series"]]}
        if pr.can("volume"):
            out["volume"] = card["volume"]
        return out

    @app.get("/api/v1/routers/{aet}/senders")
    def api_senders(request: Request, aet: str, dir: str = "recv", p: str = "7d"):
        pr = need(request, "transfers", html=False)
        if dir not in ("recv", "sent"):
            raise HTTPException(400, "dir musí byť recv alebo sent")
        with db.connect() as c:
            r = get_router(c, aet, pr)
            return stats.sender_stats(c, pr, r["id"], dir, p)

    @app.get("/api/v1/routers/{aet}/transfers")
    def api_transfers(request: Request, aet: str, dir: str = "recv", p: str = "7d", page: int = 1, q: str = ""):
        pr = need(request, "transfers", html=False)
        if dir not in ("recv", "sent"):
            raise HTTPException(400, "dir musí byť recv alebo sent")
        with db.connect() as c:
            r = get_router(c, aet, pr)
            return stats.transfer_list(c, pr, r["id"], dir, p, page, q=q)

    @app.get("/api/v1/routers/{aet}/forward-cache")
    def api_fc(request: Request, aet: str):
        pr = need(request, "fwcache", html=False)
        with db.connect() as c:
            r = get_router(c, aet, pr)
            return [{"dest": f["dest"], "name": f["dest_name"], "studies": f["studies"], "size_bytes": f["size_bytes"], "created_at": f["created_at"], "attempts": f["max_attempts"]}
                    for f in latest_fc(c, r["id"])]

    @app.get("/api/v1/alerts")
    def api_alerts(request: Request):
        need(request, "fwcache", html=False)
        with db.connect() as c:
            return [dict(a) for a in c.execute("SELECT a.id,r.aet,a.kind,a.severity,a.message,a.first_seen,a.last_seen FROM alerts a JOIN routers r ON r.id=a.router_id WHERE a.resolved_at IS NULL ORDER BY a.first_seen")]

    # ---- RSS -------------------------------------------------------------------------------
    def rss(title: str, link: str, items: list[tuple[str, str, str, str]]) -> Response:
        body = "".join(f"<item><title>{escape(t)}</title><description>{escape(d)}</description><guid isPermaLink=\"false\">{escape(g)}</guid><pubDate>{escape(pd)}</pubDate></item>" for t, d, g, pd in items)
        xml = f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{escape(title)}</title><link>{escape(link)}</link><description>{escape(title)}</description>{body}</channel></rss>'
        return Response(xml, media_type="application/rss+xml")

    def _rfc(ts: str) -> str:
        return format_datetime(datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").astimezone())

    @app.get("/rss/alerts.xml")
    def rss_alerts(request: Request):
        need(request, "fwcache", html=False)
        with db.connect() as c:
            rows = c.execute("SELECT a.id,r.aet,a.message,a.first_seen FROM alerts a JOIN routers r ON r.id=a.router_id WHERE a.resolved_at IS NULL ORDER BY a.first_seen DESC").fetchall()
        return rss("Upozornenia ePACS Monitor", f"https://{cfg.hostname}:{cfg.port}/", [(f"{r['aet']}: {r['message']}", r["message"], f"alert-{r['id']}", _rfc(r["first_seen"])) for r in rows])

    @app.get("/rss/summary.xml")
    def rss_summary(request: Request):
        need(request, "stats", html=False)
        with db.connect() as c:
            subject, text, _ = mailer.build_summary(c, 1, datetime.now())
        return rss("Súhrn ePACS Monitor", f"https://{cfg.hostname}:{cfg.port}/", [(subject, text, "summary-" + datetime.now().strftime("%Y%m%d"), format_datetime(datetime.now().astimezone()))])

    @app.get("/rss/router/{aet}.xml")
    def rss_router(request: Request, aet: str):
        pr = need(request, "fwcache", html=False)
        with db.connect() as c:
            r = get_router(c, aet, pr)
            rows = c.execute("SELECT id,ts,level,message FROM log_events WHERE router_id=? ORDER BY ts DESC LIMIT 50", (r["id"],)).fetchall()
        return rss(f"Udalosti {aet}", f"https://{cfg.hostname}:{cfg.port}/routers/{aet}", [(f"[{x['level']}] {x['message'][:80]}", x["message"], f"log-{x['id']}", _rfc(x["ts"])) for x in rows])

    app.state.db, app.state.vault, app.state.cfg = db, vault, cfg
    return app
