"""Štatistiky a dotazy nad uloženými prenosmi (s ohľadom na rolu a pridelené pracoviská)."""
from __future__ import annotations

import re
import sqlite3
from collections import Counter
from datetime import datetime, timedelta

from .db import AUX_MODALITIES, fold_text
from .security import Principal

PERIODS = {"today": "Dnes", "7d": "7 dní", "30d": "30 dní", "year": "Rok"}
WEEKDAYS = ["Po", "Ut", "St", "Št", "Pi", "So", "Ne"]
FMT = "%Y-%m-%d %H:%M:%S"


def fmt_bytes(n: int | None) -> str:
    if not n:
        return "0 B" if n == 0 else "—"
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    v = float(n)
    i = 0
    while v >= 1024 and i < len(units) - 1:
        v /= 1024
        i += 1
    s = f"{v:.0f}" if v >= 100 or i == 0 else f"{v:.2f}".rstrip("0").rstrip(".")
    return f"{s.replace('.', ',')} {units[i]}"


def buckets(p: str, now: datetime) -> list[tuple[str, datetime, datetime]]:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    out: list[tuple[str, datetime, datetime]] = []
    if p == "today":
        for i in range(12):
            s = midnight + timedelta(hours=2 * i)
            out.append((str(2 * i), s, s + timedelta(hours=2)))
    elif p == "7d":
        for i in range(6, -1, -1):
            s = midnight - timedelta(days=i)
            out.append((WEEKDAYS[s.weekday()], s, s + timedelta(days=1)))
    elif p == "30d":
        for i in range(29, -1, -1):
            s = midnight - timedelta(days=i)
            out.append((str(s.day), s, s + timedelta(days=1)))
    else:  # year
        y, m = now.year, now.month
        months = []
        for _ in range(12):
            months.append((y, m))
            m -= 1
            if m == 0:
                y, m = y - 1, 12
        for y, m in reversed(months):
            s = datetime(y, m, 1)
            e = datetime(y + (m == 12), (m % 12) + 1, 1)
            out.append((str(m), s, e))
    return out


def period_bounds(p: str, now: datetime) -> tuple[datetime, datetime]:
    b = buckets(p, now)
    return b[0][1], b[-1][2]


def scope_sql(principal: Principal, router_ids: list[int]) -> tuple[str, list]:
    clauses, params = [], []
    for rid in principal.router_ids(router_ids):
        sites = principal.site_filter(rid)
        if sites is None:
            clauses.append("router_id=?")
            params.append(rid)
        elif sites:
            clauses.append(f"(router_id=? AND party IN ({','.join('?' * len(sites))}))")
            params.extend([rid, *sites])
    return (("(" + " OR ".join(clauses) + ")") if clauses else "0") + " AND NOT aux_only(modalities)", params


def all_router_ids(conn: sqlite3.Connection) -> list[int]:
    return [r["id"] for r in conn.execute("SELECT id FROM routers ORDER BY aet")]


def visible_routers(conn: sqlite3.Connection, principal: Principal) -> list[sqlite3.Row]:
    ids = set(principal.router_ids(all_router_ids(conn)))
    return [r for r in conn.execute("SELECT * FROM routers ORDER BY aet") if r["id"] in ids]


def _delta(cur: int, prev: int) -> str:
    if not prev:
        return "bez porovnania"
    pct = round((cur - prev) / prev * 100)
    return f"{pct:+d} % oproti predchádzajúcemu obdobiu"


def overview(conn: sqlite3.Connection, principal: Principal, p: str, now: datetime) -> dict:
    p = p if p in PERIODS else "today"
    start, end = period_bounds(p, now)
    span = end - start
    ids = all_router_ids(conn)
    sc, sp = scope_sql(principal, ids)

    def rows(a: datetime, b: datetime, extra: str = "", params: list | None = None):
        return conn.execute(
            f"SELECT router_id,direction,party,started_at,modalities,size_bytes FROM transfers "
            f"WHERE {sc} AND started_at>=? AND started_at<? {extra}",
            [*sp, a.strftime(FMT), b.strftime(FMT), *(params or [])],
        ).fetchall()

    cur = rows(start, end)
    prev = rows(start - span, start)
    count = lambda rs, d: sum(1 for r in rs if r["direction"] == d)  # noqa: E731
    vol = lambda rs: sum(r["size_bytes"] or 0 for r in rs)  # noqa: E731

    bk = buckets(p, now)
    series = [{"label": l, "recv": 0, "sent": 0} for l, _, _ in bk]
    for r in cur:
        t = datetime.strptime(r["started_at"], FMT)
        for i, (_, s, e) in enumerate(bk):
            if s <= t < e:
                series[i][r["direction"]] += 1
                break
    mx = max([1] + [max(s["recv"], s["sent"]) for s in series])
    for s in series:
        s["recv_h"] = max(2, round(s["recv"] / mx * 170)) if s["recv"] else 2
        s["sent_h"] = max(2, round(s["sent"] / mx * 170)) if s["sent"] else 2

    alerts = []
    if principal.can("fwcache"):
        alerts = [dict(a) for a in conn.execute(
            """SELECT a.*, r.aet FROM alerts a JOIN routers r ON r.id=a.router_id
               WHERE a.resolved_at IS NULL ORDER BY a.first_seen""")]
    routers = []
    for r in visible_routers(conn, principal):
        mine = [x for x in cur if x["router_id"] == r["id"]]
        pend = sum(1 for a in alerts if a["router_id"] == r["id"])
        queued = 0
        if principal.can("fwcache"):
            lt = conn.execute("SELECT MAX(ts) t FROM fc_snapshots WHERE router_id=?", (r["id"],)).fetchone()["t"]
            if lt:
                queued = conn.execute("SELECT COUNT(*) c FROM fc_snapshots WHERE router_id=? AND ts=? AND dest<>''", (r["id"], lt)).fetchone()["c"]
        routers.append({
            "id": r["id"], "aet": r["aet"], "label": r["label"], "recv": count(mine, "recv"), "sent": count(mine, "sent"),
            "volume": fmt_bytes(vol(mine)), "pending": pend, "queued": queued, "ok": pend == 0 and not r["fail_count"],
            "last_ok": r["last_ok_at"], "error": r["last_error"],
        })
    senders = Counter(r["party"] for r in cur if r["direction"] == "recv" and r["party"])
    top = senders.most_common(6)
    top_max = top[0][1] if top else 1
    mods: Counter = Counter()
    n_mod = 0
    for r in cur:
        toks = {t for t in re.split(r"[\\,;/\s]+", (r["modalities"] or "").upper()) if t} - AUX_MODALITIES
        if toks:
            n_mod += 1
            mods.update(toks)
    return {
        "p": p, "periods": PERIODS, "series": series,
        "kpi": {
            "recv": count(cur, "recv"), "sent": count(cur, "sent"), "volume": fmt_bytes(vol(cur)),
            "d_recv": _delta(count(cur, "recv"), count(prev, "recv")), "d_sent": _delta(count(cur, "sent"), count(prev, "sent")),
            "d_vol": _delta(vol(cur), vol(prev)), "stuck": len(alerts),
        },
        "routers": routers, "alerts": alerts,
        "senders": [{"name": n, "n": c, "pct": round(c / top_max * 100)} for n, c in top],
        "mods": [{"k": k, "v": f"{round(c / n_mod * 100)} %"} for k, c in mods.most_common(6)] if n_mod else [],
    }


def transfer_list(conn: sqlite3.Connection, principal: Principal, router_id: int, direction: str,
                  p: str, page: int = 1, per: int = 50, q: str = "") -> dict:
    now = datetime.now()
    start, end = period_bounds(p if p in PERIODS else "7d", now)
    q = " ".join((q or "").split())[:80]
    if q:  # hladanie prehliada celu ulozenu historiu, nie len zvolene obdobie
        start, end = datetime(2000, 1, 1), now + timedelta(days=1)
    sites = principal.site_filter(router_id)
    if router_id not in principal.router_ids([router_id]):
        return {"rows": [], "total": 0, "page": 1, "pages": 1}
    where = "router_id=? AND direction=? AND started_at>=? AND started_at<? AND NOT aux_only(modalities)"
    params: list = [router_id, direction, start.strftime(FMT), end.strftime(FMT)]
    if sites is not None:
        if not sites:
            return {"rows": [], "total": 0, "page": 1, "pages": 1}
        where += f" AND party IN ({','.join('?' * len(sites))})"
        params += sites
    if q:
        # kazde slovo musi sediet (v mene pacienta - len ak rola smie vidiet mena -, odosielatelovi, popise alebo UID)
        cols = ["party", "description", "study_uid"] + (["patient_name"] if principal.can("names") else [])
        for word in q.split():
            like = "%" + fold_text(word).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where += " AND (" + " OR ".join(f"fold({c}) LIKE ? ESCAPE '\\'" for c in cols) + ")"
            params += [like] * len(cols)
    total = conn.execute(f"SELECT COUNT(*) c FROM transfers WHERE {where}", params).fetchone()["c"]
    pages = max(1, -(-total // per))
    page = min(max(1, page), pages)
    rs = conn.execute(
        f"SELECT * FROM transfers WHERE {where} ORDER BY started_at DESC LIMIT ? OFFSET ?", [*params, per, (page - 1) * per]
    ).fetchall()
    show_names = principal.can("names")
    out = []
    for r in rs:
        dur = None
        if r["ended_at"]:
            dur = int((datetime.strptime(r["ended_at"], FMT) - datetime.strptime(r["started_at"], FMT)).total_seconds())
        out.append({
            "time": r["started_at"][:16],
            "party": r["party"], "patient": (r["patient_name"] or "") if show_names else None,
            "mod": r["modalities"], "desc": r["description"], "series": r["series"], "images": r["images"],
            "size": fmt_bytes(r["size_bytes"]) if principal.can("volume") else "", "dur": _dur(dur),
            "completed": r["completed"],
        })
    return {"rows": out, "total": total, "page": page, "pages": pages, "q": q}


def sender_stats(conn: sqlite3.Connection, principal: Principal, router_id: int, direction: str, p: str) -> dict:
    """Statistika podla odosielatela (recv) alebo prijemcu (sent) za obdobie; respektuje rolu a pridelene pracoviska."""
    now = datetime.now()
    start, end = period_bounds(p if p in PERIODS else "7d", now)
    empty = {"rows": [], "total": 0, "studies": 0, "volume": ""}
    if router_id not in principal.router_ids([router_id]):
        return empty
    sites = principal.site_filter(router_id)
    where = "router_id=? AND direction=? AND started_at>=? AND started_at<? AND party<>'' AND NOT aux_only(modalities)"
    params: list = [router_id, direction, start.strftime(FMT), end.strftime(FMT)]
    if sites is not None:
        if not sites:
            return empty
        where += f" AND party IN ({','.join('?' * len(sites))})"
        params += sites
    rs = conn.execute(
        f"SELECT party, COUNT(*) n, COALESCE(SUM(images),0) images, COALESCE(SUM(size_bytes),0) size, MAX(started_at) last "
        f"FROM transfers WHERE {where} GROUP BY party ORDER BY n DESC, party", params).fetchall()
    total = sum(r["n"] for r in rs)
    top = rs[0]["n"] if rs else 1
    show_volume = principal.can("volume")
    rows = [{"party": r["party"], "n": r["n"], "share": round(r["n"] / total * 100, 1) if total else 0, "pct": round(r["n"] / top * 100),
             "images": r["images"], "size": fmt_bytes(r["size"]) if show_volume else "", "size_bytes": r["size"] if show_volume else None,
             "last": r["last"][:16]} for r in rs]
    return {"rows": rows, "total": len(rows), "studies": total, "volume": fmt_bytes(sum(r["size"] for r in rs)) if show_volume else ""}


def _dur(sec: int | None) -> str:
    if sec is None:
        return ""
    return f"{sec // 60} min {sec % 60} s" if sec >= 60 else f"{sec} s"


def export_stats(conn: sqlite3.Connection, principal: Principal, start: datetime, end: datetime, by: set[str],
                 direction: str = "all", aet: str = "") -> list[dict]:
    """Agregovane statistiky pre export (bez udajov o pacientoch). `by` obsahuje podmnožinu {day, org, mod}.
    Pri rozdeleni podla modality sa studia s viacerymi modalitami zapocita do kazdej z nich."""
    ids = all_router_ids(conn)
    sc, sp = scope_sql(principal, ids)
    where, params = f"{sc} AND started_at>=? AND started_at<?", [*sp, start.strftime(FMT), end.strftime(FMT)]
    if direction in ("recv", "sent"):
        where += " AND direction=?"
        params.append(direction)
    if aet:
        where += " AND router_id=(SELECT id FROM routers WHERE aet=?)"
        params.append(aet)
    names = {r["id"]: r["aet"] for r in conn.execute("SELECT id, aet FROM routers")}
    agg: dict[tuple, list[int]] = {}
    for r in conn.execute(f"SELECT router_id,direction,party,started_at,modalities,images,size_bytes FROM transfers WHERE {where}", params):
        mods = [""]
        if "mod" in by:
            mods = sorted({t for t in re.split(r"[\\,;/\s]+", (r["modalities"] or "").upper()) if t} - AUX_MODALITIES) or ["?"]
        for m in mods:
            key = (names.get(r["router_id"], ""), r["direction"], r["started_at"][:10] if "day" in by else "",
                   (r["party"] or "?") if "org" in by else "", m)
            a = agg.setdefault(key, [0, 0, 0])
            a[0] += 1
            a[1] += r["images"] or 0
            a[2] += r["size_bytes"] or 0
    show_volume = principal.can("volume")
    return [{"router": k[0], "direction": k[1], "day": k[2], "org": k[3], "mod": k[4], "studies": v[0], "images": v[1],
             "size_bytes": v[2] if show_volume else None} for k, v in sorted(agg.items(), key=lambda kv: (kv[0][2], kv[0][0], kv[0][1], kv[0][3], kv[0][4]))]
