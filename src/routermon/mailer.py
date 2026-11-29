"""E-mailové notifikácie (SMTP cez SSL/TLS) a pravidelné súhrny. Správy neobsahujú mená pacientov."""
from __future__ import annotations

from .i18n import tr
import json
import smtplib
import sqlite3
import ssl
from datetime import datetime, timedelta
from email.message import EmailMessage

from .db import get_setting, set_setting
from .security import Vault

DEFAULT_SMTP = {
    "host": "", "port": 465, "security": "ssl", "user": "", "password_enc": "", "sender": "", "recipients": [],
    "tls_verify": "system", "check_host": True, "legacy_tls": False, "ca_pem": "",
    "daily": False, "daily_time": "07:00", "weekly": False, "weekly_day": 0, "weekly_time": "07:30",
    "monthly": False, "alert_stuck": True, "alert_down": True, "repeat_hours": 12,
}


def load_settings(conn: sqlite3.Connection) -> dict:
    raw = get_setting(conn, "smtp")
    d = dict(DEFAULT_SMTP)
    if raw:
        d.update(json.loads(raw))
    return d


def save_settings(conn: sqlite3.Connection, d: dict) -> None:
    set_setting(conn, "smtp", json.dumps(d, ensure_ascii=False))


def tls_context(s: dict) -> ssl.SSLContext:
    """TLS kontext podla nastavenia: systemove CA | vlastna (interna) CA | bez overenia; volitelne uvolnene pravidla pre stare certifikaty."""
    mode = s.get("tls_verify", "system")
    if mode == "none":
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    elif mode == "ca":
        if not s.get("ca_pem"):
            raise ValueError("Je zvolená vlastná CA, ale nebola nahraná.")
        ctx = ssl.create_default_context(cadata=s["ca_pem"])
        ctx.check_hostname = bool(s.get("check_host", True))
    else:
        ctx = ssl.create_default_context()
        ctx.check_hostname = bool(s.get("check_host", True))
    if s.get("legacy_tls"):
        if hasattr(ssl, "VERIFY_X509_STRICT"):  # stare CA casto nemaju Authority Key Identifier
            ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
        # stare certifikaty (SHA-1, kratke RSA kluce) a stary TLS - iba na vyslovne zapnutie
        try:
            ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
        except ssl.SSLError:
            ctx.set_ciphers("DEFAULT:@SECLEVEL=1")
        try:
            ctx.minimum_version = ssl.TLSVersion.TLSv1
        except (ValueError, ssl.SSLError):
            pass
    return ctx


def parse_ca(data: bytes) -> tuple[str, str]:
    """Nacita CA certifikat(y) (PEM alebo DER). Vrati (PEM, popis)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    try:
        certs = x509.load_pem_x509_certificates(data)
    except ValueError:
        try:
            certs = [x509.load_der_x509_certificate(data)]
        except ValueError:
            raise ValueError("Súbor nie je certifikát (očakáva sa .crt/.cer/.pem).") from None
    pem = "".join(c.public_bytes(serialization.Encoding.PEM).decode() for c in certs)
    return pem, "; ".join(c.subject.rfc4514_string() for c in certs)


def send_mail(s: dict, vault: Vault, subject: str, text: str, html: str | None = None, to: list[str] | None = None) -> None:
    rcpt = to or s["recipients"]
    if not s["host"] or not rcpt:
        raise ValueError("SMTP server alebo príjemcovia nie sú nastavení.")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, s["sender"] or s["user"], ", ".join(rcpt)
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    ctx = tls_context(s)
    pw = vault.decrypt(s["password_enc"])
    if s["security"] == "starttls":
        with smtplib.SMTP(s["host"], int(s["port"]), timeout=30) as smtp:
            smtp.starttls(context=ctx)
            if s["user"]:
                smtp.login(s["user"], pw)
            smtp.send_message(msg)
    else:  # implicitné SSL, štandardne port 465
        with smtplib.SMTP_SSL(s["host"], int(s["port"]), context=ctx, timeout=30) as smtp:
            if s["user"]:
                smtp.login(s["user"], pw)
            smtp.send_message(msg)


def mail_lang(conn: sqlite3.Connection) -> str:
    from .i18n import norm_lang
    return norm_lang(get_setting(conn, "mail_lang") or get_setting(conn, "ui_lang"))


def build_summary(conn: sqlite3.Connection, days: int, now: datetime, lang: str | None = None) -> tuple[str, str, str]:
    lang = lang or mail_lang(conn)
    L = {
        "sk": dict(rd="prijaté", sd="odoslané", vol="objem", day="denný", week="týždenný", month="mesačný", subj="súhrn", head="Súhrn za posledných {n} dní.",
                   al="Zaseknuté / upozornenia ({n}):", none="Bez upozornení.", nonames="Správa neobsahuje mená pacientov."),
        "cs": dict(rd="přijaté", sd="odeslané", vol="objem", day="denní", week="týdenní", month="měsíční", subj="souhrn", head="Souhrn za posledních {n} dní.",
                   al="Zaseknuté / upozornění ({n}):", none="Bez upozornění.", nonames="Zpráva neobsahuje jména pacientů."),
        "en": dict(rd="received", sd="sent", vol="volume", day="daily", week="weekly", month="monthly", subj="summary", head="Summary for the last {n} days.",
                   al="Stuck / alerts ({n}):", none="No alerts.", nonames="This message contains no patient names."),
    }[lang]
    since = (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    lines = []
    for r in conn.execute("SELECT id, aet FROM routers ORDER BY aet"):
        c = conn.execute(
            "SELECT direction, COUNT(*) n, COALESCE(SUM(size_bytes),0) b FROM transfers WHERE router_id=? AND started_at>=? GROUP BY direction",
            (r["id"], since),
        ).fetchall()
        d = {x["direction"]: x for x in c}
        recv, sent = d.get("recv"), d.get("sent")
        gib = ((recv["b"] if recv else 0) + (sent["b"] if sent else 0)) / 1024**3
        lines.append(f"{r['aet']}: {L['rd']} {recv['n'] if recv else 0}, {L['sd']} {sent['n'] if sent else 0}, {L['vol']} {gib:.1f} GiB")
    alerts = conn.execute(
        "SELECT a.message, r.aet FROM alerts a JOIN routers r ON r.id=a.router_id WHERE a.resolved_at IS NULL ORDER BY a.first_seen"
    ).fetchall()
    label = L["day"] if days == 1 else L["week"] if days == 7 else L["month"]
    subject = f"ePACS Monitor: {label} {L['subj']} {now.strftime('%d. %m. %Y')}"
    body = [L["head"].format(n=days), "", *lines, ""]
    body += [L["al"].format(n=len(alerts)), *[f"- {a['aet']}: {tr(a['message'], lang)}" for a in alerts]] if alerts else [L["none"]]
    body += ["", L["nonames"]]
    text = "\n".join(body)
    html = "<html><body><p>" + "<br>".join(x.replace("&", "&amp;").replace("<", "&lt;") for x in body) + "</p></body></html>"
    return subject, text, html


def _due(last: str | None, now: datetime, hhmm: str, weekday: int | None = None, monthly: bool = False) -> bool:
    h, m = (int(x) for x in hhmm.split(":"))
    if now.hour * 60 + now.minute < h * 60 + m:
        return False
    if weekday is not None and now.weekday() != weekday:
        return False
    if monthly and now.day != 1:
        return False
    return not last or last[:10] != now.strftime("%Y-%m-%d")


def process(conn: sqlite3.Connection, vault: Vault, now: datetime) -> None:
    """Odošle okamžité upozornenia a pravidelné súhrny. Chyby odosielania sa neprepisujú do výnimky."""
    s = load_settings(conn)
    if not s["host"] or not s["recipients"]:
        return
    retry = get_setting(conn, "smtp_retry_after")
    if retry and now.strftime("%Y-%m-%d %H:%M:%S") < retry:
        return  # po chybe odosielania chvilu nehammerujeme SMTP server
    try:
        pending = conn.execute(
            """SELECT a.*, r.aet FROM alerts a JOIN routers r ON r.id=a.router_id WHERE a.resolved_at IS NULL"""
        ).fetchall()
        due = []
        for a in pending:
            if a["kind"] == "stuck" and not s["alert_stuck"]:
                continue
            if a["kind"] == "router_down" and not s["alert_down"]:
                continue
            if not a["notified_at"] or (now - datetime.strptime(a["notified_at"], "%Y-%m-%d %H:%M:%S")).total_seconds() >= s["repeat_hours"] * 3600:
                due.append(a)
        if due:
            lang = mail_lang(conn)
            word = {"sk": "upozornenie", "cs": "upozornění", "en": "alert"}[lang]
            nonames = {"sk": "Správa neobsahuje mená pacientov.", "cs": "Zpráva neobsahuje jména pacientů.", "en": "This message contains no patient names."}[lang]
            subj = f"ePACS Monitor: {word} ({len(due)})"
            text = "\n".join(f"- {a['aet']}: {tr(a['message'], lang)}" for a in due) + "\n\n" + nonames
            send_mail(s, vault, subj, text)
            for a in due:
                conn.execute("UPDATE alerts SET notified_at=? WHERE id=?", (now.strftime("%Y-%m-%d %H:%M:%S"), a["id"]))
        for key, enabled, days, kwargs in (
            ("last_daily", s["daily"], 1, {"hhmm": s["daily_time"]}),
            ("last_weekly", s["weekly"], 7, {"hhmm": s["weekly_time"], "weekday": int(s["weekly_day"])}),
            ("last_monthly", s["monthly"], 30, {"hhmm": "07:00", "monthly": True}),
        ):
            if enabled and _due(get_setting(conn, key), now, **kwargs):
                subject, text, html = build_summary(conn, days, now)
                send_mail(s, vault, subject, text, html)
                set_setting(conn, key, now.strftime("%Y-%m-%d %H:%M:%S"))
        set_setting(conn, "smtp_last_error", "")
    except Exception as e:  # noqa: BLE001
        set_setting(conn, "smtp_last_error", f"{now:%Y-%m-%d %H:%M:%S} {e}"[:300])
        set_setting(conn, "smtp_retry_after", (now + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S"))
