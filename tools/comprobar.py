#!/usr/bin/env python3
"""
¿Está todo instalado y listo para un culto?    npm run check

Mira archivos, versiones, permisos y espacio. No carga modelos, no graba audio, no cambia nada
y no usa internet. (Con el servidor en marcha, «Ajustes → Comprobar que todo está listo» mira
además el micrófono, Whisper y la traducción de verdad.)
"""
from __future__ import annotations

import importlib.metadata
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRV = ROOT / "apps" / "whisper-server"
sys.path.insert(0, str(SRV))
ICONS = {"ok": "✅", "warn": "⚠️ ", "bad": "❌"}
results: list[str] = []


def say(level: str, text: str) -> None:
    results.append(level)
    print(ICONS[level], text)


def main() -> int:
    v = sys.version_info
    say("ok" if (3, 12) <= v[:2] <= (3, 14) else "bad", f"Python {platform.python_version()}")
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        say("warn", "No es un Mac con chip Apple: Whisper irá muy lento")

    wrong = []
    for line in (SRV / "requirements-lock.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(r"([\w.-]+)==([\w.]+)", line)
        if m:
            try:
                have = importlib.metadata.version(m.group(1))
            except importlib.metadata.PackageNotFoundError:
                have = "falta"
            if have != m.group(2):
                wrong.append(f"{m.group(1)} ({have}, se espera {m.group(2)})")
    missing = [w for w in wrong if "(falta," in w]
    if missing:
        say("bad", "Faltan piezas: " + ", ".join(missing) + ". Ejecuta:  npm run setup")
    elif wrong:
        say("warn", "Versiones distintas de las probadas: " + ", ".join(wrong))
    else:
        say("ok", "Todas las piezas, con su versión probada")

    from model_versions import cached_revision
    whisper = "Flurin17/whisper-large-v3-turbo-swiss-german"
    say(*(("ok", "Modelo Whisper descargado") if cached_revision(whisper)[0]
          else ("warn", "El modelo Whisper se descargará al primer arranque (~1,6 GB): hazlo antes del culto")))
    say(*(("ok", "Modelo de traducción listo") if (SRV / "models" / "nllb-600m-ct2" / "model.bin").exists()
          else ("bad", "Falta el modelo de traducción:  npm run setup:nllb")))

    free = shutil.disk_usage(ROOT).free / 1e9
    say("ok" if free >= 5 else "warn" if free >= 1 else "bad", f"Disco libre: {free:.0f} GB")

    home = Path.home()
    if any(str(ROOT).startswith(str(home / d)) for d in ("Documents", "Desktop", "Library/Mobile Documents")):
        say("warn", "La carpeta está en Documentos, el Escritorio o iCloud: si se sincroniza, puede faltar un "
                    "archivo en pleno culto. Es mejor ~/dev/traductor")
    unreadable = []
    for base in (ROOT / "apps", ROOT / "tools"):
        for p in base.rglob("*"):
            if ".venv" in p.parts or not p.is_file():
                continue
            try:
                with p.open("rb") as f:
                    f.read(1)
            except OSError:
                unreadable.append(str(p.relative_to(ROOT)))
    say(*(("bad", f"{len(unreadable)} archivos no se pueden leer (¿iCloud los quitó del disco?): "
           + ", ".join(unreadable[:3])) if unreadable else ("ok", "Todos los archivos se pueden leer")))

    for secret in (".secret-sala", ".clave-puente", ".sala-actual.json"):
        p = SRV / secret
        if p.exists() and os.stat(p).st_mode & 0o077:
            say("warn", f"Otros usuarios de este ordenador pueden leer {secret}. Ciérralo con:  chmod 600 \"{p}\"")

    with socket.socket() as s:
        s.settimeout(1)
        busy = s.connect_ex(("127.0.0.1", 8765)) == 0
    say("warn" if busy else "ok", "El servidor ya está en marcha (puerto 8765 ocupado)" if busy else "Puerto 8765 libre")

    if platform.system() == "Darwin":
        power = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, check=False).stdout
        if "Battery Power" in power:
            say("warn", "El Mac va con batería: enchúfalo para el culto")

    print()
    if "bad" in results:
        print("Hay algo que arreglar antes de usarlo.")
        return 1
    print("Listo." if "warn" not in results else "Se puede usar; revisa los avisos.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
