"""
Lo mínimo para que un reinicio a mitad del culto no eche a nadie: PIN, identificador de la
sala, número de la última frase y las últimas frases con sus traducciones.

  - Un solo archivo en este ordenador (.sala-actual.json), que solo puede leer su dueño.
    No va a git ni sale del Mac.
  - Al pulsar «Terminar evento» se borran las frases y queda solo el PIN nuevo. Si nadie lo
    pulsa, caduca a las 6 horas: el siguiente arranque lo elimina.
  - Con  --no-recordar-sala  no se escribe nada (y un reinicio cambia el PIN, como antes).
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger("whisper-server")

MAX_AGE = 6 * 3600        # igual que la validez de los pases de los móviles
KEEP_LINES = 60           # suficiente para que un móvil que vuelve recupere varios minutos


class RoomStateFile:
    def __init__(self, path: Path):
        self.path = path
        self.failed = False

    def load(self, src: str, now: float | None = None) -> dict | None:
        """La sala guardada, si es reciente y del mismo idioma. Si no, se borra y devuelve None."""
        now = now or time.time()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            ok = (isinstance(data, dict) and data.get("src") == src
                  and 0 <= now - float(data["saved"]) < MAX_AGE
                  and str(data["pin"]).isdigit() and isinstance(data["epoch"], str)
                  and isinstance(data["seq"], int) and isinstance(data["lines"], list))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError):
            ok = False
        if ok:
            return data
        self.delete()
        return None

    def save(self, data: dict) -> None:
        """Escritura completa o ninguna (nunca un archivo a medias). Nunca lanza errores."""
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({**data, "saved": time.time()}, f, ensure_ascii=False)
            os.replace(tmp, self.path)
            self.failed = False
        except OSError as exc:
            if not self.failed:
                log.warning("No se puede guardar la sala (%s): si el servidor se reinicia, cambiará el PIN", exc)
            self.failed = True

    def delete(self) -> None:
        for p in (self.path, self.path.with_name(self.path.name + ".tmp")):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                log.warning("No se pudo borrar %s: %s", p, exc)
