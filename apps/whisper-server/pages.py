"""
Páginas HTML con su política de seguridad (CSP).

Cada página solo puede ejecutar SU código: el de /js y el que lleva dentro, identificado por su
huella. Aunque un texto raro se colara en la pantalla, el navegador no lo ejecutaría. Ninguna
otra web puede meter estas páginas en un marco.
"""
from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

from aiohttp import web

_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.DOTALL)
_cache: dict[Path, tuple[int, str]] = {}

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-site",       # la página en localhost:8080 sigue pudiendo leer
    # YouTube exige saber qué página lo muestra: se manda solo el origen
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


def script_hashes(html: str) -> str:
    return " ".join("'sha256-" + base64.b64encode(hashlib.sha256(code.encode("utf-8")).digest()).decode() + "'"
                    for code in _SCRIPT.findall(html))


def policy(html: str, host: str = "") -> str:
    # Safari no incluye los WebSocket en 'self': se nombran
    sockets = f" ws://{host} wss://{host}" if re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", host or "") else ""
    return "; ".join((
        "default-src 'self'",
        f"script-src 'self' blob: {script_hashes(html)}".rstrip(),       # blob: el lector de audio
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "media-src 'self' blob:",
        f"connect-src 'self' ws://localhost:* ws://127.0.0.1:* http://localhost:* http://127.0.0.1:*{sockets}",
        "frame-src https:",                                              # el vídeo del directo
        "object-src 'none'", "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'",
    ))


async def page_response(request: web.Request, path: Path) -> web.Response:
    mtime = path.stat().st_mtime_ns
    cached = _cache.get(path)
    if cached is None or cached[0] != mtime:
        html = path.read_text(encoding="utf-8")
        cached = _cache[path] = (mtime, html)
    html = cached[1]
    return web.Response(text=html, content_type="text/html", charset="utf-8",
                        headers={"Cache-Control": "no-cache",
                                 "Content-Security-Policy": policy(html, request.host)})


async def add_security_headers(_request: web.Request, response: web.StreamResponse) -> None:
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
