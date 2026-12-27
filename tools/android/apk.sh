#!/bin/bash
# Crea el APK firmado:  bash tools/android/apk.sh   → apps/android/traductor.apk (el Mac lo ofrece en /traductor.apk)
# La primera vez crea la firma en ~/.traductor-firma y guarda su clave en el Llavero (cuenta traductor, servicio android-firma).
# HAZ UNA COPIA de esa carpeta y de la clave: sin ellas, la app ya instalada no se puede actualizar.
set -euo pipefail
cd "$(dirname "$0")/../../apps/android"
export JAVA_HOME="${TRADUCTOR_JAVA:-/Applications/Android Studio.app/Contents/jbr/Contents/Home}"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
[ -x "$JAVA_HOME/bin/java" ] && [ -d "$ANDROID_HOME" ] || { echo "Falta Android Studio con su SDK."; exit 1; }
FIRMA="$HOME/.traductor-firma/oyente.jks"
CLAVE="$(security find-generic-password -a traductor -s android-firma -w 2>/dev/null || true)"
if [ ! -f "$FIRMA" ]; then
  mkdir -p "$(dirname "$FIRMA")"; chmod 700 "$(dirname "$FIRMA")"
  if [ -z "$CLAVE" ]; then
    CLAVE="$(openssl rand -hex 24)"
    security add-generic-password -a traductor -s android-firma -w "$CLAVE"
  fi
  CLAVE="$CLAVE" "$JAVA_HOME/bin/keytool" -genkeypair -keystore "$FIRMA" -alias oyente -keyalg RSA -keysize 3072 -validity 12000 \
    -dname "CN=Traductor" -storepass:env CLAVE -keypass:env CLAVE 2>/dev/null
  chmod 600 "$FIRMA"
fi
[ -n "$CLAVE" ] || { echo "No está la clave de la firma en el Llavero (android-firma)."; exit 1; }
export TRADUCTOR_FIRMA="$FIRMA" TRADUCTOR_FIRMA_CLAVE="$CLAVE"
./gradlew --no-daemon -q testDebugUnitTest assembleRelease "$@"
cp app/build/outputs/apk/release/app-release.apk traductor.apk
"$(ls -d "$ANDROID_HOME"/build-tools/* | sort -V | tail -1)/apksigner" verify traductor.apk && ls -lh "$PWD/traductor.apk"
