"""Presmerovanie HTTP -> HTTPS na tom istom porte.

Prehliadač, ktorý otvorí adresu bez „https“, pošle na HTTPS port otvorený text. Poslucháč preto pri prijatí spojenia
pozrie prvý bajt (MSG_PEEK): TLS ClientHello (0x16/0x80) ide ďalej do uvicornu, otvorený HTTP dostane odpoveď 301/308
na https:// adresu a spojenie sa zatvorí. IP klienta ostáva zachovaná (žiadny proxy medzi tým).
"""
from __future__ import annotations

import re
import socket

_HOST_OK = re.compile(r"^[A-Za-z0-9.\-]+(:\d{1,5})?$|^\[[0-9A-Fa-f:.]+\](:\d{1,5})?$")
_PEEK_TIMEOUT = 0.15


def redirect_response(request: bytes) -> bytes:
    """Zostaví odpoveď na otvorený HTTP požiadavok (bez I/O, kvôli testom)."""
    head = request.split(b"\r\n\r\n", 1)[0].decode("latin-1", "replace")
    lines = head.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) < 2 or not parts[1].startswith("/") or any(c in parts[1] for c in "\r\n\t "):
        return b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
    host = ""
    for ln in lines[1:]:
        if ln.lower().startswith("host:"):
            host = ln.split(":", 1)[1].strip()
            break
    if not host or not _HOST_OK.match(host):
        return b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
    code = b"301 Moved Permanently" if parts[0] in ("GET", "HEAD") else b"308 Permanent Redirect"
    loc = f"https://{host}{parts[1]}".encode("latin-1", "replace")
    return b"HTTP/1.1 " + code + b"\r\nLocation: " + loc + b"\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"


class SniffSocket(socket.socket):
    """Počúvajúci socket, ktorý spojenia s otvoreným HTTP vybaví sám a TLS spojenia vráti vyššej vrstve."""

    def accept(self):  # noqa: D401
        while True:
            conn, addr = super().accept()  # BlockingIOError pri prázdnom rade sa propaguje (asyncio ho očakáva)
            try:
                conn.settimeout(_PEEK_TIMEOUT)
                try:
                    first = conn.recv(1, socket.MSG_PEEK)
                except (socket.timeout, BlockingIOError):
                    first = b"\x16"  # pomalý klient: predpokladáme TLS
                if first and (first[0] in (0x16, 0x80)) or not first:
                    conn.settimeout(None)
                    return conn, addr
                if 0x41 <= first[0] <= 0x5A:  # písmeno veľkej abecedy = metóda HTTP
                    try:
                        req = conn.recv(4096)
                        conn.sendall(redirect_response(req))
                    except OSError:
                        pass
                    conn.close()
                    continue
                conn.settimeout(None)
                return conn, addr
            except OSError:
                conn.close()
                continue


def listen(host: str, port: int, backlog: int = 100) -> SniffSocket:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    s = SniffSocket(family, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1) if not hasattr(socket, "SO_EXCLUSIVEADDRUSE") else None
    s.bind((host, port))
    s.listen(backlog)
    s.setblocking(False)
    return s
