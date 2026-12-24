"""
Whisper en su propio proceso, para poder reiniciarlo si se queda colgado.

Un hilo atascado dentro de la tarjeta gráfica no se puede parar: antes, la única salida era
cerrar el servidor entero. Con un proceso aparte, si una frase tarda más de `timeout` segundos
se cierra solo ese proceso, se vuelve a cargar el modelo y se repite la MISMA frase. Mientras,
el audio se sigue guardando y los móviles siguen conectados.

El modelo, sus opciones y el texto que devuelve son exactamente los mismos. El audio pasa por
una tubería en memoria: no se escribe en disco ni en la red. Para volver a como estaba antes:
  npm start -- --whisper-en-hilo
"""
from __future__ import annotations

import asyncio
import logging
import multiprocessing as mp
import os
import signal
import threading
import time

import numpy as np

from asr import _Base, make_transcriber

log = logging.getLogger("whisper-server")

FIRST_RETRY = 2.0        # espera antes de volver a cargar si la carga misma falla
MAX_LOAD_FAILS = 3
# El disco no entregó un archivo a tiempo (EIO, EDEADLK, ETIMEDOUT): pasa cuando iCloud lo tiene que traer
SLOW_DISK = {5, 11, 35, 60, 110}
RELOAD_LIMIT = 180.0     # volver a cargar un modelo ya descargado no puede tardar más que esto


class WhisperTimeout(RuntimeError):
    """Whisper no contestó a tiempo y se está reiniciando."""


class WhisperUnavailable(RuntimeError):
    """Whisper no se pudo cargar."""


def _exit_with(parent: int) -> None:
    """Si el servidor desaparece de golpe, este proceso se cierra, también a mitad de una carga."""
    while os.getppid() == parent:
        time.sleep(1)
    os._exit(0)


def _child(conn, level: int, factory, args: tuple, kwargs: dict, parent: int) -> None:
    """Lo que ejecuta el proceso de Whisper: cargar una vez y contestar frase a frase."""
    threading.Thread(target=_exit_with, args=(parent,), daemon=True).start()
    signal.signal(signal.SIGINT, signal.SIG_IGN)         # Ctrl+C lo gestiona el servidor
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "huggingface_hub", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        tr = factory(*args, **kwargs)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        slow = isinstance(exc, OSError) and exc.errno in SLOW_DISK
        conn.send(("slow-disk" if slow else "error", str(exc) or type(exc).__name__))
        return
    conn.send(("ready", tr.prompt_text))
    while True:
        try:
            job = conn.recv()
        except (EOFError, OSError):                      # el servidor se cerró
            return
        try:
            conn.send(("text", tr._run(*job)))
        except Exception as exc:  # noqa: BLE001
            log.exception("Error de Whisper")
            conn.send(("fail", str(exc)[:300] or type(exc).__name__))


class ProcessTranscriber(_Base):
    can_restart = True

    def __init__(self, *args, factory=make_transcriber, timeout: float = 15.0,
                 beams: int = 1, context: str = "none", **kwargs):
        super().__init__(beams, context)
        self.timeout = timeout
        self._make = (factory, args, kwargs)
        self._ctx = mp.get_context("spawn")              # «fork» no es seguro con la GPU del Mac
        self._proc = None
        self._conn = None
        self._guard = threading.Lock()                   # un solo hilo toca el proceso
        self._load_fails = 0
        self.closing = False
        self.started = threading.Event()
        self._spawn()

    # ------------------------------------------------------------------ proceso
    def _spawn(self) -> None:
        factory, args, kwargs = self._make
        self.state, self.error = "loading", ""
        self.loading_since = time.monotonic()
        ours, theirs = self._ctx.Pipe()
        self._proc = self._ctx.Process(target=_child, name="whisper", daemon=True,
                                       args=(theirs, log.getEffectiveLevel(), factory, args, kwargs, os.getpid()))
        self._proc.start()
        theirs.close()                                   # si el proceso muere, la tubería lo dice
        self._conn = ours

    def _kill(self) -> None:
        if self._proc is not None:
            self._proc.kill()                            # colgado en la GPU no atiende a terminate()
            self._proc.join(5)
        if self._conn is not None:
            self._conn.close()
        self._proc = self._conn = None

    def _wait_ready(self) -> None:
        """Espera a que el modelo esté cargado (la primera vez puede estar descargándose)."""
        begin = time.monotonic()
        while self.state == "loading" and not self.closing:
            try:
                if not self._conn.poll(0.5):
                    if self.started.is_set() and time.monotonic() - begin > RELOAD_LIMIT:
                        raise EOFError
                    continue
                kind, value = self._conn.recv()
            except (EOFError, OSError):
                kind, value = "error", "el proceso de Whisper se cerró mientras cargaba"
            if kind == "ready":
                self.state, self.prompt_text, self._load_fails = "ready", value, 0
                self.started.set()
                return
            self._load_fails += 1
            self.error = value
            self._kill()
            log.error("Whisper no se pudo cargar: %s", value)
            if kind == "slow-disk" and self._load_fails < MAX_LOAD_FAILS and not self.closing:
                self._spawn()                            # a la segunda, el archivo suele estar ya en el disco
                begin = time.monotonic()
                continue
            self.state = "error"
        if self.state != "ready":
            raise WhisperUnavailable(self.error or "Whisper se está cerrando")

    def _ensure(self) -> None:
        # Solo se reintenta la carga si alguna vez funcionó: si falta instalar algo, insistir no ayuda
        if self.state == "error" and self.started.is_set() and self._load_fails < MAX_LOAD_FAILS:
            time.sleep(FIRST_RETRY * self._load_fails)
            self._spawn()
        self._wait_ready()

    def restart(self, why: str) -> None:
        self.restarts += 1
        log.error("Whisper: %s. Se reinicia (vez %d)…", why, self.restarts)
        self._kill()
        if not self.closing:
            self._spawn()

    # ------------------------------------------------------------------ frases
    def _run(self, audio: np.ndarray, final: bool = True, previous: str = "") -> str:
        with self._guard:
            self._ensure()
            try:
                self._conn.send((np.asarray(audio, dtype=np.float32), final, previous))
                if not self._conn.poll(self.timeout):
                    self.restart(f"no contestó en {self.timeout:g} s")
                    raise WhisperTimeout(f"Whisper no contestó en {self.timeout:g} s")
                kind, value = self._conn.recv()
            except (EOFError, OSError) as exc:
                self.restart("su proceso se cerró")
                raise WhisperTimeout("el proceso de Whisper se cerró") from exc
        if kind != "text":
            raise RuntimeError(value)
        return value

    def wait_ready(self) -> None:
        with self._guard:
            self._ensure()

    def close(self) -> None:
        self.closing = True
        self._kill_quietly()

    def _kill_quietly(self) -> None:
        proc = self._proc              # sin esperar a _guard: puede tenerlo una frase atascada
        if proc is not None and proc.is_alive():
            proc.kill()
            proc.join(5)

    async def ready(self) -> None:
        await asyncio.to_thread(self.wait_ready)
