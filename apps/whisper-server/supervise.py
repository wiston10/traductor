"""Vigila las tareas de fondo: si una falla, se anota y se vuelve a poner en marcha."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable

log = logging.getLogger("whisper-server")


async def supervise(name: str, run: Callable[[], Awaitable[None]],
                    on_error: Callable[[str, Exception], None] | None = None,
                    pause: float = 0.5) -> None:
    """
    Ejecuta `run` y, si termina con un error, lo repite (esperando cada vez un poco más, como
    mucho 10 s). Si termina sola, no se repite. Antes, una excepción inesperada mataba la
    tarea en silencio y la transcripción se quedaba parada sin ningún aviso.
    """
    wait = pause
    while True:
        started = time.monotonic()
        try:
            await run()
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            if time.monotonic() - started > 60:     # llevaba tiempo bien: no es un fallo repetido
                wait = pause
            log.exception("Fallo en «%s»: se vuelve a arrancar en %.1f s", name, wait)
            if on_error:
                on_error(name, exc)
            await asyncio.sleep(wait)
            wait = min(10.0, wait * 2)
