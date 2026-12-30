# Traductor — apuntador para intérpretes

Herramienta gratuita para una organización sin ánimo de lucro. Ayuda a la persona que
**interpreta en vivo** una prédica: mientras el predicador habla (alemán, suizo alemán,
francés o inglés), en la pantalla del intérprete aparece lo que se dice y una traducción
automática, a un ritmo que se puede leer. El intérprete lee, corrige y habla.

Además, los **oyentes** pueden seguir la prédica en su móvil, cada uno en su idioma (15 idiomas),
escaneando un código QR (`npm run start:sala`), y **escucharla** con la voz que elija (botón **Escuchar**).

El reconocimiento de voz y la traducción pueden correr en el navegador o en el propio Mac, sin claves ni pagos.
La sala para móviles usa además Azure (plan gratuito) para traducir y para las voces de **Escuchar**; es opcional:
sin él, traduce el Mac y lee la voz del móvil.

## Cómo funciona

```text
 Directo (YouTube…) o micrófono
            │ audio
            ▼
 ┌──────────────────────────┐   alemán estándar, francés, inglés
 │ Motor de voz             │── Whisper suizo-alemán (por defecto: en el Mac, sin internet)
 │                          │── Chrome (opcional: envía el audio a Google)
 └──────────────────────────┘
            │ texto original
            ▼
 NLLB-200 en el Mac (15 idiomas) o, si no está, el traductor de Chrome + glosario bíblico
            │ texto traducido
            ▼
 Pantalla del intérprete: ritmo de lectura ajustable + línea guía
            │
            └──► Móviles de los oyentes (QR + PIN, misma Wi-Fi): cada uno en su idioma
```

## Estructura

| Carpeta | Qué es | Estado |
|---|---|---|
| `apps/web` | La página del apuntador (`index.html` + `js/`), la del oyente, la sala y la corrección | **En uso** |
| `apps/whisper-server` | Servidor local con Whisper ajustado a suizo alemán; también sirve la página | **En uso** |
| `apps/puente` | Opcional: página en tu hosting para que los móviles entren por internet | En uso |
| `tools` | Instalador, comprobación, glosario y conversión de modelos | En uso |

La app de iPhone (Expo) está guardada en la rama `archivo/movil`: se retomará con la fase de oyentes.

## Puesta en marcha (Mac con chip Apple)

Hace falta macOS 14 o posterior, Python 3.12 a 3.14 y unos 8 GB de disco. Una sola vez:
```bash
npm run setup
```
```bash
npm run check
```
`setup` instala las piezas con versiones fijas y el traductor. `check` dice si falta algo.

Cada culto: **doble clic en `Traductor.command`**. Arranca el servidor con la sala para móviles,
evita que el Mac se duerma y abre la página en Chrome. Desde la Terminal es lo mismo que
`npm run start:sala`; con `npm start` funciona solo en este ordenador, sin móviles.
La página está en **http://localhost:8765** (Google Chrome en ordenador).

1. Elige los idiomas y de dónde viene el **Audio**. Si quieres ver el directo, pega su enlace y pulsa
   **Mostrar al lado**. **Comprobar que todo está listo** revisa micrófono, voz, traducción y móviles.
2. La voz se reconoce en este Mac (**Whisper**). Para una prédica en francés, inglés u otro idioma,
   arranca con `npm start -- --model turbo --language fr`, o elige **Chrome** en **Ajustes → Voz** sabiendo que envía el audio a Google.
3. Pulsa **Empezar** y, si usas el audio del directo, comparte la pestaña con **«Compartir audio»**.
4. Mientras transmites, la barra solo tiene lo necesario: parar, tamaño de letra, ritmo de lectura y
   «Al día». La línea guía, los idiomas, el audio y todo lo demás están en **Ajustes**.
   Al parar, el texto se queda en pantalla para **Descargar**; con **Borrar** vuelves a la preparación.
5. Mira el **semáforo** de arriba a la derecha: verde «Todo bien», naranja con retraso, rojo si algo falla.

Si se corta la conexión con el servidor, la página vuelve a conectar sola y no pierde lo dicho (guarda
hasta 15 segundos). Si se reinicia el servidor, el PIN y las últimas frases se conservan.

Para que los oyentes lo sigan en el móvil, abre **http://localhost:8765/sala** (código QR y PIN para
proyectar). Al acabar, pulsa allí **Terminar evento**: borra las frases y crea un PIN nuevo.

Más detalles: [`apps/web/README.md`](apps/web/README.md) y
[`apps/whisper-server/README.md`](apps/whisper-server/README.md).

## Glosario bíblico

La página trae un glosario incorporado (alemán, francés e inglés → español) con unos
600 nombres bíblicos, libros y términos de iglesia por idioma. Se genera a partir de
Biblias antiguas de dominio público:

```bash
python3 tools/fetch_bibles.py    # una vez: descarga las Biblias a data/bibles/ (no van a git)
python3 tools/build_glossary.py  # genera apps/web/glossary/*.json y apps/whisper-server/vocab/de.txt
```

Para corregir un término, añádelo en **Ajustes → tus términos** (manda sobre el incorporado)
o, si es un error del generador, en `BLACKLIST`/`MODERN` dentro de `tools/build_glossary.py`.

## Antes de usarlo en un culto

Sigue [`CULTO_DE_PRUEBA.md`](CULTO_DE_PRUEBA.md): lista de comprobación, qué observar y cómo
sacar el informe automático de rendimiento (`apps/whisper-server/report.py`).

## Pruebas

```bash
npm test   # páginas + servidor + puente PHP (si hay PHP), sin modelos; también en GitHub en cada push
```

Licencias de los modelos (dos son solo para uso no comercial): [`AVISO_LICENCIAS.md`](AVISO_LICENCIAS.md).

## Arranque automático en el Mac

`bash tools/mac/servicio.sh instalar` hace que la sala arranque al iniciar sesión, sin ventana, y crea el icono
**Traductor** (en `~/Applications`) para abrirla, encenderla o apagarla. Apagada, vuelve en el próximo inicio de sesión.
Si `Traductor.command` está abierto, espera a que se cierre. El Mac solo se mantiene despierto mientras alguien
transmite o escucha. Las opciones están en `tools/mac/opciones.sh` y el registro en
`~/Library/Logs/org.traductor.sala.log`. Para quitarlo: `bash tools/mac/servicio.sh desinstalar`.

## App para Android

`bash tools/android/apk.sh` (necesita Android Studio) crea `apps/android/traductor.apk`. Con la sala encendida, los móviles
de la misma Wi-Fi lo descargan en `http://IP-DEL-MAC:8765/traductor.apk`; la dirección exacta aparece en la página de la
sala. Android pedirá permiso para «instalar apps desconocidas». Funciona desde Android 8.

La app escanea el QR, abre la misma página que el navegador y **sigue sonando con la pantalla apagada**. En la misma red se
conecta sin cifrar (http), como el navegador; fuera de ella solo abre direcciones https con PIN.

La firma se crea la primera vez en `~/.traductor-firma` y su clave queda en el Llavero (`android-firma`). **Haz una copia de
las dos**: sin ellas no se pueden publicar actualizaciones de la app ya instalada. Al cambiar la app, sube `versionCode` en
`apps/android/app/build.gradle.kts`.

## Privacidad

- Motor **Whisper** (por defecto): el audio no sale del Mac.
- Motor **Chrome**: el audio se envía a Google para reconocer la voz. La página lo avisa al elegirlo.
- La traducción se hace en el ordenador (NLLB en el Mac o el traductor de Chrome), salvo con Azure.
- **Traductor de Azure** (`--traducir-con azure`; `Traductor.command` y `npm run start:sala` lo llevan): el **texto
  transcrito** de la prédica se envía a Microsoft. El audio no.
- **Voces naturales** (`--voz azure`; también en los dos): mientras alguien escucha con
  una de ellas, el **texto traducido** se envía a Microsoft para crear el audio. La voz del predicador no se envía.
  Con `npm run start:sala -- --voz off --traducir-con mac` no sale nada.
- Qué se guarda en el Mac, y solo en el Mac:
  - El PIN y las últimas frases del evento, para seguir tras un reinicio (`.sala-actual.json`, solo lo
    puede leer tu usuario). Se borran con **Terminar evento** o a las 6 horas. Se desactiva con `--no-recordar-sala`.
  - Tiempos de funcionamiento, sin texto (`metrics/`). Se desactiva con `--no-metrics`.
  - Audio y texto, **solo** si activas «Guardar para entrenamiento» con permiso de quien predica. Cada
    sesión se puede borrar en **Corregir**; con `--caducidad-dias 90` se borran solas.
- Con el puente, el hosting guarda el texto de las últimas 200 frases hasta «Terminar evento» (o 6 horas).

## Recomendaciones

- Guarda el proyecto **fuera de iCloud** (por ejemplo `~/dev/traductor`): iCloud puede
  quitar archivos del disco mientras se trabaja, también las librerías de `.venv`, y entonces el
  servidor tarda minutos en arrancar o falla. `npm run check` y `Traductor.command` avisan si pasa.
  Si mueves la carpeta, borra `apps/whisper-server/.venv` y ejecuta `npm run setup`: el entorno de
  Python guarda la ruta antigua.
- La calidad depende sobre todo del audio: mejor un cable desde la mesa de sonido o el
  audio del directo que un micrófono al fondo de la sala.
