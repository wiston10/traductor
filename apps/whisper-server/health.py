"""
¿Va todo bien? Resume el estado en un semáforo que entiende cualquiera.

    ok     «Todo bien»
    warn   «Con retraso de 6 s», «Whisper va lento»…
    alert  algo que hay que atender ya: «Traducción interrumpida: sigue el intérprete»

Los umbrales salen de la auditoría de diciembre de 2026: son una propuesta para ajustar con
los primeros cultos, no una medición. Nunca guarda ni enseña el texto de la prédica.
"""
from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

WINDOW = 300.0            # los errores y descartes cuentan durante 5 minutos
RANK = {"ok": 0, "warn": 1, "alert": 2}

# id: (aviso, alerta)
LIMITS = {
    "whisper": (4.0, 6.0),        # segundos por frase (9 de cada 10)
    "translation": (3.0, 8.0),    # del final de la frase a los móviles (9 de cada 10)
    "total": (12.0, 18.0),        # de la primera palabra a los móviles (9 de cada 10)
    "silent": (12.0, 20.0),       # hay voz pero no sale texto
    "pending": (4, 7),            # frases esperando traducción (más de 3 / más de 6)
    "errors": (1, 3),             # en 5 minutos
    "dropped": (0.05, 0.10),      # parte de las frases que se descartan
    "memory": (2.0, 1.0),         # GB libres (menos es peor)
    "disk": (5.0, 1.0),           # GB libres
}
WHISPER_NOTICE = 8.0      # Whisper lleva tanto con una sola frase: avisar ya
SLOW_LOAD = 120.0         # cargar un modelo ya descargado tarda mucho menos: avisar de que algo pasa


def p90(values) -> float:
    v = sorted(values)
    return v[min(len(v) - 1, int(round(0.9 * (len(v) - 1))))] if v else 0.0


def grade(name: str, value: float, extra: float = 0.0) -> str:
    warn, alert = (limit + extra for limit in LIMITS[name])
    if warn > alert:                                  # cuanto menos, peor
        return "alert" if value < alert else "warn" if value < warn else "ok"
    return "alert" if value >= alert else "warn" if value >= warn else "ok"


class Health:
    def __init__(self, clock=time.monotonic, wait: float = 0.0, longer: float = 0.0):
        """`wait`: espera elegida para unir frases; `longer`: segundos de más que puede durar una frase."""
        self.clock = clock
        self.wait, self.longer = wait, max(0.0, longer)      # retraso elegido: no es una avería
        self.t0 = clock()
        self.whisper: deque[float] = deque(maxlen=20)
        self.translation: deque[float] = deque(maxlen=20)
        self.total: deque[float] = deque(maxlen=20)
        self.last_timing = -1e9
        self.errors: deque[tuple[float, str]] = deque(maxlen=200)
        self.phrases: deque[tuple[float, bool]] = deque(maxlen=400)    # (cuándo, descartada)
        self.voice_since: float | None = None
        self.whisper_since: float | None = None        # Whisper trabajando en una frase desde…
        self.last_phrase: float | None = None
        self.operator_reconnects = 0
        self.memory_gb: float | None = None
        self.disk_gb: float | None = None
        self.thermal = ""

    # --- lo que va pasando ---
    def error(self, where: str) -> None:
        self.errors.append((self.clock(), where))

    def voice(self, speaking: bool) -> None:
        if speaking and self.voice_since is None:
            self.voice_since = self.clock()

    def quiet(self) -> None:
        self.voice_since = None

    def phrase(self, dropped: bool) -> None:
        now = self.clock()
        self.phrases.append((now, dropped))
        self.voice_since = None
        if not dropped:
            self.last_phrase = now

    def whisper_step(self, seconds: float) -> None:
        self.whisper.append(seconds)
        self.last_timing = self.clock()

    def translated(self, seconds: float) -> None:
        self.translation.append(seconds)
        self.last_timing = self.clock()

    def delivered(self, seconds: float) -> None:
        self.total.append(seconds)
        self.last_timing = self.clock()

    # --- el resumen ---
    def report(self, *, transcriber=None, room=None, active: bool = False) -> dict:
        now = self.clock()
        items: list[dict] = []

        def add(name: str, level: str, text: str) -> None:
            if level != "ok":
                items.append({"id": name, "level": level, "text": text})

        state = getattr(transcriber, "state", "ready")
        if state == "loading":
            again = getattr(transcriber, "restarts", 0) > 0
            secs = now - getattr(transcriber, "loading_since", now)
            add("whisper_state", "alert" if again and active else "warn",
                "Whisper se está reiniciando: el audio se guarda y saldrá enseguida" if again
                else "Cargando Whisper…" if secs < SLOW_LOAD
                else f"Whisper lleva {secs / 60:.0f} min cargando. La primera vez descarga el modelo; si no lo es, "
                     "ciérralo y ejecuta  npm run check")
        elif state == "error":
            add("whisper_state", "alert", f"Whisper no arranca: {getattr(transcriber, 'error', '')}")
        elif self.whisper_since is not None and now - self.whisper_since >= WHISPER_NOTICE:
            secs = now - self.whisper_since
            can = getattr(transcriber, "can_restart", False)
            add("whisper_state", "alert", f"Whisper no responde desde hace {secs:.0f} s: sigue el intérprete"
                + ("" if can else ". Si no vuelve, cierra el servidor y ejecútalo otra vez"))

        if room is not None and room.translator is not None:
            tr_state = getattr(room.translator, "state", "ready")
            if tr_state == "loading":
                add("translation_state", "warn", "Cargando el traductor…")
            elif tr_state == "error":
                add("translation_state", "alert", f"El traductor no arranca: {room.translator.error}")
            elif room.translation_paused:
                add("translation_state", "alert", "Traducción interrumpida: sigue el intérprete")
            add("pending", grade("pending", room.pending), f"{room.pending} frases esperando traducción")

        # Los tiempos solo dicen algo si son recientes
        if now - self.last_timing < 120:
            if self.total:
                add("total", grade("total", p90(self.total), self.wait + self.longer), f"Con retraso de {p90(self.total):.0f} s")
            if self.whisper:
                add("whisper", grade("whisper", p90(self.whisper)),
                    f"Whisper va lento: {p90(self.whisper):.1f} s por frase")
            if self.translation:
                add("translation", grade("translation", p90(self.translation), self.wait),
                    f"La traducción tarda {p90(self.translation):.1f} s")
        if active and self.voice_since is not None:
            silent = now - self.voice_since
            add("silent", grade("silent", silent, self.longer), f"Se oye voz, pero no sale texto desde hace {silent:.0f} s")

        recent = [w for t, w in self.errors if now - t < WINDOW]
        if recent:
            kinds = ", ".join(sorted(set(recent)))
            add("errors", grade("errors", len(recent)),
                f"{len(recent)} {'fallo' if len(recent) == 1 else 'fallos'} en 5 minutos ({kinds})")
        phrases = [d for t, d in self.phrases if now - t < WINDOW]
        if len(phrases) >= 20:
            share = sum(phrases) / len(phrases)
            add("dropped", grade("dropped", share), f"Se descarta el {100 * share:.0f} % de las frases: ¿música o ruido?")
        if self.memory_gb is not None:
            add("memory", grade("memory", self.memory_gb),
                f"Queda poca memoria ({self.memory_gb:.1f} GB): cierra otros programas")
        if self.disk_gb is not None:
            add("disk", grade("disk", self.disk_gb), f"Queda poco disco ({self.disk_gb:.0f} GB)")
        if self.thermal:
            add("thermal", "warn", self.thermal)

        items.sort(key=lambda i: -RANK[i["level"]])
        level = items[0]["level"] if items else "ok"
        return {"level": level, "text": items[0]["text"] if items else "Todo bien", "items": items}

    def numbers(self, *, transcriber=None, room=None) -> dict:
        """Cifras para /healthz y para comparar cultos."""
        now = self.clock()
        r = lambda v: round(v, 2)  # noqa: E731
        return {
            "uptime_s": round(now - self.t0),
            "whisper": {"state": getattr(transcriber, "state", "ready"),
                        "restarts": getattr(transcriber, "restarts", 0),
                        "p90_s": r(p90(self.whisper)),
                        "busy_s": r(now - self.whisper_since) if self.whisper_since is not None else 0},
            "translation": {"state": getattr(room.translator, "state", "ready") if room and room.translator else "off",
                            "p90_s": r(p90(self.translation)),
                            "pending": room.pending if room else 0,
                            "paused": bool(room and room.translation_paused)},
            "total_p90_s": r(p90(self.total)),
            "last_phrase_s": round(now - self.last_phrase) if self.last_phrase is not None else None,
            "errors_5min": sum(now - t < WINDOW for t, _ in self.errors),
            "operator_reconnects": self.operator_reconnects,
            "memory_gb": self.memory_gb, "disk_gb": self.disk_gb, "thermal": self.thermal or None,
        }

    # --- el ordenador ---
    async def check_machine(self, folder: Path) -> None:
        self.memory_gb, self.disk_gb, self.thermal = await asyncio.to_thread(machine_state, folder)


# ---------------------------------------------------------------------------
# Memoria, disco y temperatura (sin instalar nada; si algo no se puede leer, no se dice)
# ---------------------------------------------------------------------------
def parse_vm_stat(text: str) -> float | None:
    """GB que macOS puede dar a un programa: páginas libres + inactivas + especulativas + purgables."""
    size = re.search(r"page size of (\d+) bytes", text)
    if not size:
        return None
    pages = 0
    for name in ("free", "inactive", "speculative", "purgeable"):
        m = re.search(rf"Pages {name}:\s+(\d+)", text)
        pages += int(m.group(1)) if m else 0
    return round(pages * int(size.group(1)) / 1e9, 2)


def parse_thermal(text: str) -> str:
    m = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", text)
    if m and int(m.group(1)) < 100:
        return f"El Mac está caliente y va al {m.group(1)} %: ponlo en un sitio fresco"
    return ""


def _output(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def machine_state(folder: Path) -> tuple[float | None, float | None, str]:
    memory, thermal = None, ""
    if sys.platform == "darwin":
        memory = parse_vm_stat(_output("vm_stat"))
        thermal = parse_thermal(_output("pmset", "-g", "therm"))
    else:
        try:
            m = re.search(r"MemAvailable:\s+(\d+) kB", Path("/proc/meminfo").read_text())
            memory = round(int(m.group(1)) * 1024 / 1e9, 2) if m else None
        except OSError:
            pass
    try:
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        disk = round(shutil.disk_usage(folder).free / 1e9, 1)
    except OSError:
        disk = None
    return memory, disk, thermal
