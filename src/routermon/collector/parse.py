"""Čisté funkcie na spracovanie údajov z routera (bez I/O, ľahko testovateľné)."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime

_SIZE_RE = re.compile(r"^\s*([\d\s.,]+?)\s*([kKMGT]?i?B)\s*$")
_UNITS = {"B": 1, "KB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4,
          "KIB": 1024, "MIB": 1024**2, "GIB": 1024**3, "TIB": 1024**4}

HEADER_MAP = {
    "date": "date", "sender": "party", "recipient": "party", "sender aet": "party", "recipient aet": "party", "source": "party", "receiver": "party", "patient": "patient",
    "patient ident.": "patient_ref", "uid": "study_uid", "modalities": "modalities",
    "description": "description", "# of series": "series", "# of images": "images",
    "size": "size", "completed": "completed", "start time": "start", "end time": "end",
    "destination": "dest", "destination name": "dest_name", "# of studies": "studies",
    "created": "created", "order": "order", "to send": "to_send", "send attempts": "attempts",
    "study date": "study_date", "total images": "total_images",
}


def parse_size(text: str | None) -> int | None:
    if not text:
        return None
    m = _SIZE_RE.match(text.replace("\xa0", " "))
    if not m:
        return None
    num = m.group(1).replace(" ", "").replace(",", ".")
    try:
        return int(float(num) * _UNITS[m.group(2).upper()])
    except (ValueError, KeyError):
        return None


def parse_int(text: str | None) -> int | None:
    if text is None:
        return None
    digits = re.sub(r"[^\d-]", "", str(text))
    return int(digits) if digits not in ("", "-") else None


def parse_dt(text: str | None) -> str | None:
    """Vráti 'YYYY-MM-DD HH:MM:SS' (lokálny čas routera) alebo None."""
    if not text:
        return None
    t = text.strip().replace("\xa0", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(t, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None


def norm_header(h: str) -> str:
    return re.sub(r"\s+", " ", (h or "").replace("\xa0", " ")).strip().lower()


def normalize_row(headers: list[str], cells: list[str]) -> dict:
    out: dict = {}
    for h, c in zip(headers, cells):
        key = HEADER_MAP.get(norm_header(h))
        if key:
            out[key] = (c or "").replace("\xa0", " ").strip()
    return out


def _has(hs: set, *needles: str) -> bool:
    return any(n in h for h in hs for n in needles)


def pick_best(grids: list[dict], pred) -> dict | None:
    """SmartClient vykreslí hlavičku a telo tabuľky ako samostatné prvky s rovnakými hlavičkami (jeden býva prázdny).
    Z tabuliek vyhovujúcich podmienke vyberie tú s najviac riadkami."""
    cands = [g for g in grids if pred({norm_header(h) for h in g["headers"]})]
    return max(cands, key=lambda g: len(g["rows"])) if cands else None


def classify_grids(grids: list[dict]) -> dict:
    """Záložka História prenosov: tabuľka so stĺpcom Sender = prijaté prenosy (history), tabuľka so stĺpcom Recipient = odoslané (sent)."""
    return {
        "history": pick_best(grids, lambda hs: _has(hs, "sender", "from")),
        "received": None,
        "sent": pick_best(grids, lambda hs: _has(hs, "recipient", "receiver")),
    }


def make_transfer(source: str, direction: str, row: dict, store_names: bool) -> dict | None:
    started = parse_dt(row.get("start")) or parse_dt(row.get("date"))
    if not started:
        return None
    party = row.get("party", "")
    uid = row.get("study_uid", "")
    uniq = hashlib.sha1("|".join([source, party, uid, started]).encode()).hexdigest()
    completed = row.get("completed")
    return {
        "source": source, "direction": direction, "party": party, "started_at": started,
        "ended_at": parse_dt(row.get("end")),
        "completed": None if completed is None else int(completed.strip().lower() in ("yes", "ano", "áno", "true", "1")),
        "patient_name": (row.get("patient") or None) if store_names else None,
        "study_uid": uid, "modalities": row.get("modalities", ""), "description": row.get("description", ""),
        "series": parse_int(row.get("series")), "images": parse_int(row.get("images")),
        "size_bytes": parse_size(row.get("size")), "uniq": uniq,
    }


# ---- log ------------------------------------------------------------------------------------
_LOG_HEAD = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)[,.]\d+\s+(\w+)\s+\[([^\]]*)\]\s+(\S+?):\s*(.*)$")
_ASSOC = re.compile(r"association to \[([^@\]\s]+)@([^:\]\s]+):(\d+)\]")
_REASON = re.compile(r"reason:\s*(\d+)\s*-\s*([\w\-]+)")
_RESULT = re.compile(r"result:\s*(\d+)\s*-\s*([\w\-]+)")

REASON_TEXT = {
    "called-AE-title-not-recognized": "AE title cieľa nerozpoznaný",
    "calling-AE-title-not-recognized": "AE title odosielateľa nerozpoznaný",
    "no-reason-given": "odmietnuté bez udania dôvodu",
}


def parse_log(text: str, levels: tuple[str, ...] = ("ERROR", "WARN")) -> list[dict]:
    """Vytiahne z textu logu chybové udalosti; k chybe pripojí cieľ a dôvod odmietnutia."""
    events: list[dict] = []
    cur: dict | None = None
    for line in text.splitlines():
        m = _LOG_HEAD.match(line)
        if m:
            ts, level, thread, logger, msg = m.groups()
            cur = None
            if level.upper() in levels:
                cur = {"ts": ts, "level": level.upper(), "source": logger.split(".")[-1], "message": msg.strip(),
                       "dest": None, "reason": None}
                a = _ASSOC.search(msg)
                if a:
                    cur["dest"] = a.group(1)
                events.append(cur)
            continue
        if cur is not None and ("A-ASSOCIATE-RJ" in line or "reason:" in line):
            r = _REASON.search(line)
            if r:
                cur["reason"] = r.group(2)
    for e in events:
        e["uniq"] = hashlib.sha1(f"{e['ts']}|{e['level']}|{e['message']}|{e['reason']}".encode()).hexdigest()
    return events


def reason_text(reason: str | None) -> str:
    if not reason:
        return ""
    return REASON_TEXT.get(reason, reason)
