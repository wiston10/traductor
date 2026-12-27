"""
Puente con el hosting: el Mac publica cada frase y su traducción en api.php,
y los móviles las recogen allí (apps/puente/). El Mac no queda abierto a internet.

  - Cada frase nueva o traducida se marca y se envía en el siguiente envío (cada 0,25 s como mucho).
  - Cada 5 s se envía una señal aunque no haya frases: así el hosting sabe que el Mac sigue en directo.
  - La respuesta dice qué idiomas escuchan los móviles: la sala los traduce como si estuvieran aquí.
  - Si el hosting no responde, se guarda lo pendiente y se reintenta (la prédica no se para).
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Awaitable, Callable

from net import tls_context
from supervise import supervise

log = logging.getLogger("whisper-server")

HERE = Path(__file__).resolve().parent
KEY_FILE = HERE / ".clave-puente"
Post = Callable[[str, dict, str], Awaitable[dict]]


def load_key(value: str = "", path: Path = KEY_FILE) -> str:
    """La clave: la de --puente-clave o la del archivo .clave-puente (fuera de git)."""
    key = (value or "").strip()
    if not key and path.exists():
        key = path.read_text(encoding="utf-8").strip()
    if len(key) < 24:
        raise SystemExit(f"Puente: falta la clave (al menos 24 caracteres). Ponla en {path} "
                         "(la misma que en config.php del hosting).")
    return key


class _Http:
    """Envíos por una conexión que se mantiene abierta: sin repetir la negociación https en cada frase."""

    def __init__(self):
        self._session = None

    async def __call__(self, url: str, body: dict, key: str) -> dict:
        import aiohttp
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8),
                                                  connector=aiohttp.TCPConnector(ssl=tls_context()))
        async with self._session.post(url, json=body, headers={"X-Clave": key}) as r:
            data = await r.json(content_type=None)
            if r.status != 200:
                raise RuntimeError(f"el hosting respondió {r.status}: {data}")
            return data

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None


class Bridge:
    def __init__(self, url: str, key: str, room, post: Post | None = None,
                 every: float = 0.25, heartbeat: float = 5.0):
        self.url = url
        self.key = key
        self.room = room
        self._post = post or _Http()
        self._ending = False                     # hay que decirle al hosting que borre el evento
        self.every = every
        self.heartbeat = heartbeat
        self.dirty: set[int] = set()
        self.langs: dict[str, int] = {}
        self.listeners = 0
        self.ok = False
        self.errors = 0
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._last = 0.0

    @property
    def base(self) -> str:
        """Dirección de la página de los móviles (la carpeta de api.php)."""
        return self.url.rsplit("/", 1)[0]

    def line_changed(self, seq: int) -> None:
        self.dirty.add(seq)
        self._wake.set()

    def poke(self) -> None:
        """Algo cambió (p. ej. empezó o terminó el directo): enviar ya."""
        self._wake.set()

    def end_event(self) -> None:
        """El evento terminó: el hosting borra las frases y los oyentes en el próximo envío."""
        self.dirty.clear()
        self.langs, self.listeners = {}, 0
        self._ending = True
        self.poke()

    def _payload(self, seqs: list[int]) -> dict:
        lines = []
        for ln in self.room.lines:
            if ln.seq in seqs:
                # «fail»: idiomas en los que se muestra el original marcado («*» = no hay traductor)
                fail = sorted(ln.failed - set(ln.tr)) if self.room.translator else ["*"]
                lines.append({"seq": ln.seq, "text": ln.text, "tr": dict(ln.tr), "fail": fail})
        body = {"epoch": self.room.epoch, "src": self.room.src, "pin": self.room.pin,
                "live": self.room.operator is not None, "lines": lines}
        if self._ending:
            body["end"] = True
        return body

    async def send_once(self) -> bool:
        seqs = sorted(self.dirty)
        self.dirty.difference_update(seqs)
        body = self._payload(seqs)
        try:
            data = await self._post(f"{self.url}?a=push", body, self.key)
        except Exception as exc:  # noqa: BLE001
            self.dirty.update(seqs)                    # se reintenta en el siguiente envío
            self.errors += 1
            if self.ok or self.errors == 1:
                log.warning("Puente: el hosting no responde (%s). Se reintenta.", str(exc)[:120])
            self.ok = False
            return False
        if not self.ok:
            log.info("Puente conectado: %s", self.base)
        self.ok, self.errors = True, 0
        if body.get("end"):
            self._ending = False
        self._last = time.monotonic()
        langs = {str(k): int(v) for k, v in (data.get("langs") or {}).items()}
        new = [k for k in langs if k not in self.langs]
        self.langs, self.listeners = langs, int(data.get("listeners", 0))
        if new:
            await self.room.remote_langs_changed(new)
        return True

    async def run(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.heartbeat)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            ok = await self.send_once()
            await asyncio.sleep(self.every if ok else min(10.0, 1.0 * 2 ** min(self.errors, 4)))

    def start(self) -> None:
        if self._task is None:
            self._wake.set()                           # primer envío enseguida: el hosting ya tiene el PIN
            self._task = asyncio.create_task(supervise("puente", self.run))

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None
        if self.dirty or self.room.operator is None:
            try:
                await asyncio.wait_for(self.send_once(), timeout=3)
            except Exception:  # noqa: BLE001
                pass
        if hasattr(self._post, "close"):
            await self._post.close()
