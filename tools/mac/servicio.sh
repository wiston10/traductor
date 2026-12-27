#!/bin/bash
# Arranque automático del traductor al iniciar sesión en el Mac, y el icono para encenderlo y apagarlo.
#   bash tools/mac/servicio.sh instalar      lo prepara (empieza en el próximo inicio de sesión)
#   bash tools/mac/servicio.sh desinstalar   lo quita todo
#   … encender | apagar | estado             lo que usa el icono
# «apagar» dura hasta que se encienda o se vuelva a iniciar sesión.
set -u
AQUI="$(cd "$(dirname "$0")" && pwd)"
RAIZ="$(cd "$AQUI/../.." && pwd)"
NOMBRE="${TRADUCTOR_NOMBRE:-org.traductor.sala}"
PUERTO="${TRADUCTOR_PUERTO:-8765}"
PLIST="$HOME/Library/LaunchAgents/$NOMBRE.plist"
APP="$HOME/Applications/Traductor.app"
REGISTRO="$HOME/Library/Logs/$NOMBRE.log"
DOMINIO="gui/$(id -u)"

ocupado() { /usr/sbin/lsof -nP -iTCP:"$PUERTO" -sTCP:LISTEN >/dev/null 2>&1; }
cargado() { launchctl print "$DOMINIO/$NOMBRE" >/dev/null 2>&1; }
xml() { sed 's/&/\&amp;/g;s/</\&lt;/g;s/>/\&gt;/g' <<<"$1"; }

# apagado · cargando · listo · directo · terminal (abierto con Traductor.command, no por el servicio)
estado() {
  if ocupado; then
    cargado && [ "$(launchctl print "$DOMINIO/$NOMBRE" | awk '$1=="pid"{print $3; exit}')" = \
      "$(/usr/sbin/lsof -nP -tiTCP:"$PUERTO" -sTCP:LISTEN | head -1)" ] || { echo terminal; return; }
    if curl -s -m 3 "http://127.0.0.1:$PUERTO/api/room" | grep -q '"operator": true'; then echo directo; else echo listo; fi
  elif cargado; then echo cargando
  else echo apagado; fi
}

escribir_plist() {
  mkdir -p "$(dirname "$PLIST")" "$(dirname "$REGISTRO")"
  cat > "$PLIST" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$NOMBRE</string>
  <key>ProgramArguments</key><array>
    <string>/bin/bash</string><string>$(xml "$AQUI/servicio.sh")</string><string>servir</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>ThrottleInterval</key><integer>20</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>ExitTimeOut</key><integer>15</integer>
  <key>StandardOutPath</key><string>$(xml "$REGISTRO")</string>
  <key>StandardErrorPath</key><string>$(xml "$REGISTRO")</string>
</dict></plist>
P
  plutil -lint -s "$PLIST"
}

crear_app() {
  local tmp; tmp="$(mktemp -d)"
  mkdir -p "$HOME/Applications"
  sed "s|@SERVICIO@|$AQUI/servicio.sh|" "$AQUI/icono.applescript" > "$tmp/app.applescript"
  osacompile -o "$tmp/Traductor.app" "$tmp/app.applescript" || return 1
  cp "$AQUI/Traductor.icns" "$tmp/Traductor.app/Contents/Resources/applet.icns"
  rm -f "$tmp/Traductor.app/Contents/Resources/Assets.car"
  plutil -remove CFBundleIconName "$tmp/Traductor.app/Contents/Info.plist" 2>/dev/null
  codesign --force --sign - "$tmp/Traductor.app" 2>/dev/null
  rm -rf "$APP" && mv "$tmp/Traductor.app" "$APP" && rm -rf "$tmp" && touch "$APP"
}

case "${1:-}" in
  servir)                                        # lo llama macOS, no una persona
    while ocupado; do sleep 10; done             # abierto a mano en una ventana: se espera a que se cierre
    [ "$(stat -f %z "$REGISTRO" 2>/dev/null || echo 0)" -gt 5000000 ] && : > "$REGISTRO"
    . "$AQUI/opciones.sh"
    cd "$RAIZ/apps/whisper-server" || exit 1
    # shellcheck disable=SC2086
    exec .venv/bin/python server.py "${OPCIONES[@]}" --despierto ${TRADUCTOR_EXTRA:-} ;;
  encender)
    [ -f "$PLIST" ] || escribir_plist
    cargado || launchctl bootstrap "$DOMINIO" "$PLIST" ;;
  apagar)
    if cargado; then launchctl bootout "$DOMINIO/$NOMBRE"; fi ;;
  estado) estado ;;
  instalar)
    [ -x "$RAIZ/apps/whisper-server/.venv/bin/python" ] || { echo "Falta instalarlo: npm run setup"; exit 1; }
    escribir_plist && crear_app || exit 1
    echo "Listo. Arrancará solo al iniciar sesión. Icono: $APP" ;;
  desinstalar)
    if cargado; then launchctl bootout "$DOMINIO/$NOMBRE"; fi
    rm -f "$PLIST"; rm -rf "$APP"; echo "Quitado." ;;
  *) sed -n 2,7p "$0"; exit 1 ;;
esac
