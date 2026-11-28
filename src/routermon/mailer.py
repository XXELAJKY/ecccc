"""E-mailové notifikácie (SMTP cez SSL/TLS) a pravidelné súhrny. Správy neobsahujú mená pacientov."""
from __future__ import annotations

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


def send_mail(s: dict, vault: Vault, subject: str, text: str, html: str | None = None, to: list[str] | None = None) -> None:
    rcpt = to or s["recipients"]
    if not s["host"] or not rcpt:
        raise ValueError("SMTP server alebo príjemcovia nie sú nastavení.")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, s["sender"] or s["user"], ", ".join(rcpt)
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    ctx = ssl.create_default_context()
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


def build_summary(conn: sqlite3.Connection, days: int, now: datetime) -> tuple[str, str, str]:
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
        lines.append(f"{r['aet']}: prijaté {recv['n'] if recv else 0}, odoslané {sent['n'] if sent else 0}, objem {gib:.1f} GiB")
    alerts = conn.execute(
        "SELECT a.message, r.aet FROM alerts a JOIN routers r ON r.id=a.router_id WHERE a.resolved_at IS NULL ORDER BY a.first_seen"
    ).fetchall()
    label = "denný" if days == 1 else "týždenný" if days == 7 else "mesačný"
    subject = f"Router Monitor: {label} súhrn {now.strftime('%d. %m. %Y')}"
    body = [f"Súhrn za posledných {days} dní.", "", *lines, ""]
    body += [f"Zaseknuté / upozornenia ({len(alerts)}):", *[f"- {a['aet']}: {a['message']}" for a in alerts]] if alerts else ["Bez upozornení."]
    body += ["", "Správa neobsahuje mená pacientov."]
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
            subj = f"Router Monitor: upozornenie ({len(due)})"
            text = "\n".join(f"- {a['aet']}: {a['message']}" for a in due) + "\n\nSpráva neobsahuje mená pacientov."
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
