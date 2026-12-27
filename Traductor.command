#!/bin/bash
# Doble clic para arrancar el traductor con la sala para móviles y abrir la página.
# Para pararlo: Ctrl+C en esta ventana (o cerrarla).
cd "$(dirname "$0")/apps/whisper-server" || exit 1
if [ ! -x .venv/bin/python ]; then
  echo "Falta instalarlo. En esta carpeta ejecuta:  npm run setup"
  read -r -p "Pulsa Intro para cerrar."
  exit 1
fi
.venv/bin/python ../../tools/comprobar.py --solo-icloud
PAGE="http://localhost:8765"
# Abre Chrome en cuanto el servidor conteste (o el navegador de siempre, si no hay Chrome)
( for _ in $(seq 1 120); do
    if curl -s -o /dev/null --max-time 1 "$PAGE/healthz"; then
      open -a "Google Chrome" "$PAGE" 2>/dev/null || open "$PAGE"
      exit
    fi
    sleep 1
  done ) &
# Frases más enteras, algo más tarde: trozos de 5 a 12 s y hasta 5 s de espera por si la frase sigue
# --voz azure y --traducir-con azure envían a Microsoft el TEXTO de la prédica (nunca el audio). Para que no salga nada:
#   ./Traductor.command --voz off --traducir-con mac
# caffeinate: que el Mac no se duerma mientras el traductor esté en marcha
caffeinate -dims .venv/bin/python server.py --host 0.0.0.0 --min-seg 5 --max-seg 12 --silence 0.8 --unir-frases 5 --voz azure --traducir-con azure "$@"
echo
read -r -p "El traductor se ha parado. Pulsa Intro para cerrar."
