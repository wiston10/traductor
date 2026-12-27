"""Quién puede usar el servidor. Sin dependencias: se prueba sin aiohttp."""
from __future__ import annotations

import ipaddress
import socket
import ssl
from pathlib import Path
from urllib.parse import urlparse


def origin_allowed(origin: str | None, extra: list[str]) -> bool:
    """
    Solo páginas abiertas en este ordenador (o las que se permitan con --allow-origin).

    «null» es lo que manda un archivo abierto con doble clic, pero también cualquier web ajena
    desde un marco aislado: no se distinguen, así que se rechaza. Quien necesite abrir la página
    con doble clic puede arrancar con  --allow-origin null
    """
    if not origin:                              # programas que no son navegadores (pruebas, curl)
        return True
    if origin in extra:
        return True
    if origin == "null":
        return False
    try:
        return urlparse(origin).hostname in {"localhost", "127.0.0.1", "::1"}
    except ValueError:
        return False


def host_name(host: str | None) -> str:
    """«localhost:8765» → «localhost»; «[::1]:8765» → «::1»."""
    try:
        return (urlparse(f"//{host or ''}").hostname or "").lower()
    except ValueError:
        return ""


def host_allowed(host: str | None, extra: set[str] | frozenset[str] = frozenset()) -> bool:
    """
    ¿La dirección que escribió el navegador (cabecera Host) es de este servidor?

    Una web ajena puede hacer que SU nombre apunte a 127.0.0.1 («DNS rebinding») y así parecer
    local. Para eso necesita un nombre propio: las direcciones numéricas, localhost, el nombre
    de este ordenador y los nombres configurados (`extra`) son seguros; cualquier otro, no.
    """
    name = host_name(host)
    if not name:
        return False
    if name == "localhost" or name in extra:
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    own = socket.gethostname().lower()
    return name in {own, own.split(".")[0], own.split(".")[0] + ".local"}


LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}

# Lo único que pueden abrir los móviles de la sala. Todo lo demás (audio, corrección,
# frases guardadas, modo idea, estado del servidor) solo desde este ordenador.
PUBLIC_PATHS = {"/oyente", "/ws/oyente", "/oyente.webmanifest", "/traductor.apk"}


def tls_context() -> ssl.SSLContext:
    """
    Certificados para salir a internet. El Python de python.org no trae ninguno hasta ejecutar su
    «Install Certificates»: entonces se usan los del propio macOS. La comprobación nunca se desactiva.
    """
    ctx = ssl.create_default_context()
    if not ctx.cert_store_stats()["x509_ca"] and Path("/etc/ssl/cert.pem").exists():
        ctx.load_verify_locations("/etc/ssl/cert.pem")
    return ctx


def is_local(remote: str | None) -> bool:
    return (remote or "") in LOOPBACK


def is_public_path(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith("/voz/")


def same_origin(origin: str | None, host: str | None) -> bool:
    """La página que conecta es la que sirve este mismo servidor (los móviles)."""
    if not origin or not host:
        return False
    try:
        return urlparse(origin).netloc.lower() == host.lower()
    except ValueError:
        return False


def client_address(remote: str | None, headers) -> str:
    """
    Dirección a la que contar los PIN fallidos. Detrás de un túnel todos los móviles llegan
    desde 127.0.0.1: se usa la última dirección que añadió el túnel (las anteriores las puede
    inventar quien se conecta). El límite global cubre lo que esto no pueda distinguir.
    """
    if is_local(remote):
        for name in ("CF-Connecting-IP", "X-Real-IP", "X-Forwarded-For"):
            value = headers.get(name)
            if value:
                return value.split(",")[-1].strip()[:64]
    return remote or "?"


def lan_ip() -> str | None:
    """Dirección de este ordenador en la red local (la que deben usar los móviles)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))      # no envía nada: solo elige la interfaz de salida
        ip = s.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None
    finally:
        s.close()
