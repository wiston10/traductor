#!/usr/bin/env bash
# Instala todo lo necesario en un Mac con chip Apple. Se puede repetir: no rehace lo que ya está.
#   npm run setup        (o: bash tools/instalar.sh)
# No necesita permisos de administrador y no toca nada fuera de esta carpeta, salvo la caché
# de modelos de Hugging Face (~/.cache/huggingface).
set -euo pipefail
cd "$(dirname "$0")/.."
SRV="apps/whisper-server"

fail() { echo; echo "✕ $1"; exit 1; }

[ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "arm64" ] || fail "Este instalador es para Mac con chip Apple (M1 o posterior)."
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || fail "Hace falta macOS 14 (Sonoma) o posterior."

case "$PWD/" in
  "$HOME/Documents/"*|"$HOME/Desktop/"*|*"/Mobile Documents/"*)
    echo "⚠ La carpeta del proyecto está en Documentos, el Escritorio o iCloud."
    echo "  Si iCloud los sincroniza, puede quitar archivos del disco en pleno culto."
    echo "  Es mejor moverla ANTES de instalar (con el servidor parado), por ejemplo a  ~/dev/traductor"
    echo ;;
esac

if [ ! -x "$SRV/.venv/bin/python" ]; then
  PY=""
  for c in python3.14 python3.13 python3.12 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(not (3, 12) <= sys.version_info[:2] <= (3, 14))'; then PY="$c"; break; fi
  done
  [ -n "$PY" ] || fail "Hace falta Python 3.12, 3.13 o 3.14: https://www.python.org/downloads/macos/"
  echo "1/3 Preparando Python ($("$PY" --version))…"
  "$PY" -m venv "$SRV/.venv"
else
  echo "1/3 El entorno de Python ya existe."
fi

echo "2/3 Instalando las piezas (versiones fijas)…"
"$SRV/.venv/bin/python" -m pip install -q --disable-pip-version-check -r "$SRV/requirements-lock.txt"

echo "3/3 Traducción (NLLB)…"
bash tools/setup_nllb.sh

echo
echo "✔ Instalado. Compruébalo con:  npm run check"
echo "  Arranca con doble clic en «Traductor.command» o con:  npm run start:sala"
echo "  La primera vez, Whisper descarga su modelo (~1,6 GB)."
