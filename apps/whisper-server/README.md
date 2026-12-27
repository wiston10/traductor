# Servidor Whisper local (suizo alemán)

El reconocimiento de voz de Chrome está pensado para alemán estándar y falla con
el dialecto suizo. Este servidor ejecuta en tu Mac un modelo Whisper ajustado para
suizo alemán, que **escucha dialecto y escribe en alemán estándar**. Después traduce
cada frase con **NLLB-200** (también en el Mac) a los idiomas que pida la página; si NLLB
no está instalado, traduce Chrome como antes.

Gratis, sin claves y el audio no sale del ordenador.

## Requisitos
- Mac con chip Apple (M1 o posterior), 16 GB de RAM recomendados.
- macOS 14 o posterior y Python 3.12, 3.13 o 3.14.
- La primera vez descarga el modelo (~1,6 GB); después funciona sin internet
  (la traducción de Chrome también es local).

## Instalación (una sola vez)
Desde la carpeta principal del proyecto:
```bash
npm run setup
```
Instala las piezas con las versiones exactas de `requirements-lock.txt` y el traductor.
`npm run check` comprueba el resultado sin cambiar nada.

## Uso
Doble clic en `Traductor.command`, o `npm run start:sala` (con móviles) o `npm start` (sin móviles).
Abre **http://localhost:8765** en Chrome (el servidor ya sirve la página) y pulsa **Empezar**.

## Actualizar versiones
Las versiones están fijas a propósito: una actualización automática no puede romper un culto.
Para subirlas, cambia `requirements.txt` y vuelve a generar el archivo de versiones exactas:
```bash
MACOSX_DEPLOYMENT_TARGET=14.0 uv pip compile requirements.txt requirements-mt.txt --python-platform macos --python-version 3.12 -o requirements-lock.txt
```
Después `npm run setup`, `npm test` y una prueba con voz real. Los modelos también tienen su revisión
fija (`model_versions.py`); si ya hay uno descargado, se usa ese y no se busca nada en internet.

## Ajustes útiles
| Opción | Por defecto | Qué hace |
|---|---|---|
| `--partial-every 1` | 0 (apagado) | Texto provisional (en un M3 satura el Mac; ver «Configuración recomendada») |
| `--max-seg 5` | 6 | Corta antes cuando el predicador no hace pausas |
| `--silence 0.4` | 0.5 | Pausa más corta para cerrar frase |
| `--model …` | `Flurin17/whisper-large-v3-turbo-swiss-german` | Probar otro modelo, p. ej. `nizarmichaud/whisper-large-v3-turbo-swissgerman` |
| `--vocab` | apagado | Lista de nombres bíblicos para Whisper (`vocab/de.txt`). **Medir antes**: una lista con comas puede hacer que Whisper invente listas (las frases así se descartan solas) |
| `--gate-db -45` | -50 | Puerta de volumen: frases más flojas no se mandan al modelo. `-200` la apaga |
| `--beam 3` | 1 | Búsqueda más amplia en frases definitivas: quizá más acierto, seguro más lento. Medir |
| `--context confirmed` | none | Da a Whisper el final de la frase anterior como contexto. Medir |
| `--translate off` | auto | Traducción NLLB en el servidor (auto = si está instalada) |
| `--mt-beams 2` | 1 | Traducción más lenta y quizá algo más cuidada |
| `--whisper-timeout 15` | 15 | Si una frase tarda más, Whisper se reinicia solo y la repite |
| `--whisper-en-hilo` | — | Whisper dentro del servidor, como antes (no se puede reiniciar solo) |
| `--min-seg 5` | 0 (5 en la sala) | Una pausa antes de 5 s no corta (salvo que dure 2 s): Whisper recibe trozos más enteros |
| `--unir-frases 5` | 0 (5 en la sala) | Construye oraciones completas (`sentences.py`): lo último espera al trozo siguiente, o 5 s (hasta 12 s si la oración está a medias y siguen hablando). `Traductor.command` y `npm run start:sala` ya lo llevan; `npm run start:sala -- --unir-frases 0` lo quita |
| `--traducir-con azure` | mac (azure en la sala) | Traductor de Microsoft: más natural. Envía el texto de la prédica; si falla, traduce el Mac. Clave en el Llavero: cuenta `traductor`, servicio `azure-translator-key` |
| `--traductor-region` | switzerlandwest | Región del recurso Traductor de Azure |
| `--voz azure` | off (azure en la sala) | Voces naturales para los oyentes. Envía a Microsoft el texto traducido |
| `--voz-region` | switzerlandnorth | Región del recurso de Voz de Azure |
| `--voz-limite` | 480000 | Caracteres al mes; después se usa la voz del móvil |
| `--no-recordar-sala` | — | No guardar PIN ni frases para seguir tras un reinicio |
| `--caducidad-dias 90` | 0 (nunca) | Borrar solas las sesiones de entrenamiento más antiguas |
| `--allow-host NOMBRE` | — | Aceptar otro nombre de servidor (detrás de un proxy) |
| `--engine mock` | torch | Whisper **simulado**: sin modelo, para probar todo lo demás |
| `--verbose` | — | Muestra cuánto tarda cada paso |
| `--allow-origin URL` | — | Permitir que otra web (p. ej. la página publicada en GitHub Pages) use el servidor |

Si aparece «Whisper va lento», el Mac no da abasto: sube `--partial-every`
o prueba un Mac más potente.

**La sala para móviles prefiere frases enteras a rapidez:** `Traductor.command` y `npm run start:sala` llevan
`--min-seg 5 --max-seg 12 --silence 0.8 --unir-frases 5`. Con 13,6 minutos de prédica real (27.12.2026) eso da 88 trozos en
lugar de 202, y los de menos de 2 s bajan de 45 a 0: Whisper trabaja menos y la voz suena menos cortada. Para volver a lo
rápido: `npm run start:sala -- --min-seg 0 --max-seg 6 --silence 0.5 --unir-frases 0`.

## Semáforo y averías
Arriba a la derecha, la página dice cómo va todo. Los mismos datos, sin texto de la prédica, están en
http://localhost:8765/healthz

| Qué pasa | Qué hace el servidor |
|---|---|
| Se corta la página del operador | Espera 20 s sin avisar a los móviles; la página vuelve sola y manda el audio que guardó (hasta 15 s) |
| Whisper se cuelga | Pasados 15 s lo reinicia y repite esa frase. El audio se sigue guardando |
| La traducción falla o no contesta | Reintenta; si no, muestra el original marcado «sin traducir». Tras 3 fallos descansa 60 s |
| Se acumula trabajo | Corta en las pausas para no hacer trozos enormes y traduce primero los idiomas con más oyentes |
| Se reinicia el servidor | Mismo PIN y mismos pases: los móviles vuelven solos |
| El modelo aún se carga | La página abre igual y lo dice; lo que se diga mientras tanto se traduce al terminar |
| Se abre otra página de operador | La segunda no manda hasta pulsar «Transmitir desde aquí» |

## Seguridad
Solo acepta conexiones de páginas abiertas en este ordenador (`localhost`). Otra web abierta en el
navegador no puede usar el servidor a escondidas: se comprueban el origen y el nombre del servidor.
Si abres `index.html` con doble clic (dirección `file://`), Whisper no conectará: usa
http://localhost:8765 o arranca con `--allow-origin null`.

## Pruebas
```bash
npm test                      # desde la raíz: páginas + servidor
.venv/bin/python run_tests.py # solo el servidor
```
No cargan ningún modelo (Whisper y traductor simulados): cortes de frase, puerta de volumen,
filtros, glosario, frases fijas, protocolo y una prueba de punta a punta por WebSocket.
Las mismas pruebas corren solas en GitHub en cada push (`.github/workflows/ci.yml`).

## Cómo está organizado

| Archivo | Qué hace |
|---|---|
| `server.py` | Web y WebSocket: une todo lo demás |
| `segmenter.py` | Corta el audio en frases (+ puerta de volumen) |
| `asr.py` | Motores Whisper (torch, mlx, simulado) y filtros del texto |
| `translate.py` | Traducción NLLB, glosario y frases fijas (`vocab/frases-fijas.json`) |
| `dialect.py` | Dialecto → alemán estándar (`vocab/dialecto-de.json`, revisado a mano) |
| `rooms.py` | La sala: PIN, pases, reparto a los móviles por idioma, reconexión |
| `protocol.py` | Formato de los mensajes: versión y número de frase |
| `net.py` | Qué páginas pueden conectarse |
| `pages.py` | Entrega las páginas con sus cabeceras de seguridad |
| `asr_process.py` | Whisper en su propio proceso, para reiniciarlo si se cuelga |
| `health.py` | El semáforo: retraso, memoria, temperatura, errores |
| `supervise.py` | Vuelve a arrancar una tarea interna que falla |
| `room_state.py` | Recordar PIN y frases entre reinicios |
| `model_versions.py` | Revisión fija de cada modelo |
| `bridge.py` | Envío del texto al hosting (`apps/puente`) |
| `idea.py` · `metrics.py` · `training_store.py` | Modo idea · tiempos · frases guardadas |

## Traducción en el servidor (NLLB-200, 15 idiomas)

Un solo modelo traduce entre los 15 idiomas más hablados en cualquier dirección: inglés, chino,
hindi, español, árabe, francés, bengalí, portugués, indonesio, urdu, ruso, alemán, japonés,
maratí y vietnamita. Corre en el procesador, así la tarjeta gráfica queda para Whisper.
**Licencia CC BY-NC 4.0: solo uso no comercial** (ver `AVISO_LICENCIAS.md`).

```bash
npm run setup:nllb   # una vez: instala CTranslate2 y convierte el modelo (~600 MB)
npm run bench:mt     # ¿cuánto tarda en traducir a 1, 3, 5 y 15 idiomas? Objetivo: < 2 s con 15
npm run bench:mt -- --comparar   # prueba procesador/tarjeta gráfica, beams y núcleos
npm start            # ya traduce solo
```

Medido el 24.11.2026 en un MacBook Air M3 (8 frases, 14 idiomas de destino):

| Dónde | Beams | Núcleos | Media por frase | Peor |
|---|---|---|---|---|
| **Procesador (por defecto)** | **1** | **4** | **1,89 s** | 2,81 s |
| Procesador | 2 | 4 | 3,08 s | 4,36 s |
| Procesador | 1 | 8 | 2,29 s | 3,39 s |
| Tarjeta gráfica (`--mt-device mps`) | 1 | 4 | 1,62 s | 2,45 s |

Se queda el procesador: la tarjeta gráfica es solo 0,27 s más rápida y la comparte Whisper.
Probar `--mt-device mps` solo en un culto de prueba, mirando con `report.py` que Whisper no se ralentiza.
Con un solo idioma (el intérprete) tarda unos 0,6 s.
La página pide al servidor el idioma que tenga elegido como destino; si el servidor no puede,
traduce Chrome como antes. Solo se traducen los idiomas que alguien pide.
Antes de traducir se aplican **tus términos** (Ajustes, cualquier pareja de idiomas; llegan también a los
móviles), el glosario bíblico (hoy solo hacia el español) y las frases fijas
(«Amen.», «Halleluja!») en los idiomas con forma revisada.

### Sala por internet: puente en tu hosting

Con `--puente https://tu-web/traductor/api.php` los móviles entran por el hosting y el Mac
solo envía el texto (no queda abierto a internet). Instalación en `apps/puente/LEEME.md`.

### Opcional: Ollama (TranslateGemma) para los idiomas principales

TranslateGemma (Google, enero de 2026, 55 idiomas) es un modelo de lenguaje entrenado para traducir.
Suele sonar más natural que NLLB, pero escribe palabra a palabra, así que solo se usa para 2 o 3
idiomas con más oyentes; NLLB sigue con el resto **a la vez**. Si Ollama falla o tarda más de
`--llm-timeout` (4 s), esa frase la traduce NLLB; tras 3 fallos seguidos, 60 s solo con NLLB.

```bash
ollama pull translategemma              # una vez, ~3,3 GB (versión 4B)
npm run bench:ollama                    # velocidad y traducciones de NLLB frente a Ollama (es, en)
npm run bench:ollama -- --llm-langs es,en,fr --llm-model translategemma:12b
npm start -- --llm-langs es,en          # en directo
```

Sin medir todavía en el Mac. Memoria: Whisper (~1,6 GB) + NLLB (~0,6 GB) + TranslateGemma 4B
(~3,3 GB); si además se usa el modo idea (gemma3:4b) son otros ~3,3 GB. Ollama usa la tarjeta
gráfica, como Whisper: comprobar en un culto de prueba con `report.py`.

## Medir opciones de transcripción (paso 2 del plan)

Con al menos 50 frases corregidas y la sesión marcada como **Prueba**:
```bash
.venv/bin/python evaluate.py                                   # punto de partida (en directo)
.venv/bin/python evaluate.py --model suizo                     # volver a transcribir, base
.venv/bin/python evaluate.py --model suizo --beam 3            # ¿beam ayuda? ¿cuánto más lento?
.venv/bin/python evaluate.py --model suizo --context confirmed # ¿ayuda la frase anterior?
.venv/bin/python evaluate.py --model suizo --vocab             # ¿ayuda el vocabulario?
.venv/bin/python evaluate.py --model suizo --gate-db -45       # ¿la puerta quita frases buenas?
.venv/bin/python evaluate.py --sugerir-dialecto                # palabras de dialecto que corriges siempre
```
Cada línea dice el % de error y el tiempo medio por frase. Regla: se adopta una opción solo si
baja el error sin subir el tiempo más de un 20 %.

## Sala para los móviles (paso 5)

Los oyentes siguen la prédica en su móvil, cada uno en su idioma, sin instalar nada.

```bash
npm run start:sala
```
1. En el Mac, abre **http://localhost:8765/sala**: muestra el **código QR** y el **PIN** en grande
   (para proyectarlo o imprimirlo) y cuántos móviles hay conectados y en qué idiomas.
2. Los oyentes, **en la misma red Wi-Fi que el Mac**, escanean el QR (o abren la dirección y escriben el PIN)
   y eligen su idioma. Pueden agrandar la letra y ver también el original.
3. El operador usa el apuntador como siempre (http://localhost:8765) y pulsa **Empezar**: cada frase
   llega a los móviles; la traducción, ~2 s después.

**Escuchar:** cada oyente puede tocar **Escuchar** para que su móvil lea la traducción en voz alta. Siempre está
apagado al entrar.
- Cada oyente elige entre todas las voces naturales de Azure de su idioma (agrupadas por país; sin las HD) y las de su
  propio móvil («Offline»). Las de Azure solo están en la sala por Wi‑Fi, no en la página del hosting.
- La clave se guarda en el Llavero (cuenta `traductor`, servicio `azure-speech-key`) o en `AZURE_SPEECH_KEY`.
- Cada frase se pide una vez por voz y sirve a todos los que la usan: cuesta el número de **voces distintas**, no de
  oyentes (unos 40.000 caracteres por hora y voz). El gasto del mes sale en `/sala`.
- Suenan como mucho **3 voces de Azure distintas a la vez** (el plan gratuito admite 20 peticiones por minuto). Con más,
  se quedan las más usadas; los demás oyen otra de su idioma o la de su móvil.
- Si Azure falla, tarda o se acaba el cupo, esa frase la lee el móvil.
- El móvil guarda **5 s** antes de empezar (`COLCHON` en la página) y luego lee seguido. Solo vuelve a guardar tras 15 s de silencio.
- En lugar del texto grande se ve una esfera que se mueve al hablar, con la frase en pequeño; **Ver texto** lo
  muestra todo. La voz y la velocidad elegidas se recuerdan.
- Hacen falta **auriculares** y la **pantalla encendida**.
- Empieza por lo nuevo. Si se retrasa, lee más deprisa y, a partir de unos 60 s, salta a lo más reciente: el texto
  sigue completo. Lo marcado «sin traducir» no se lee.

Cómo funciona por dentro:
- Solo se traducen los idiomas que alguien escucha, todos de una vez (un lote).
- Cada frase lleva un número: un móvil que pierde la conexión recibe al volver solo lo que se perdió.
- Un solo socket por móvil (si el mismo móvil vuelve a entrar, se cierra el anterior).
- El PIN va dentro del QR. Después el móvil guarda un **pase firmado** (secreto propio del servidor en
  `.secret-sala`, no va a git) válido 6 h. Tras 8 PIN fallidos, esa dirección espera 5 minutos.
- **Seguridad:** desde la red solo se puede abrir la página del oyente y su conexión. El audio, la
  corrección, las frases guardadas y el modo idea solo funcionan desde el propio Mac.
- La primera vez, macOS preguntará si Python puede aceptar conexiones entrantes: **Permitir**.
- El PIN se conserva hasta pulsar **Terminar evento** (en `/sala`) o 6 horas. Para fijarlo: `npm run start:sala -- --pin 2026`.
- Sin https (red local) el móvil puede apagar la pantalla; los oyentes pueden subir el tiempo de bloqueo.

Medir el objetivo del paso 5 (90 % de las frases en menos de 3 s) después de un culto de prueba:
`.venv/bin/python report.py` → línea «Retraso hasta la traducción». Se mide desde que el servidor
cierra la frase (tras la pausa de 0,5 s) hasta que la traducción sale hacia los móviles.

## Prédicas en otros idiomas

El modelo suizo solo entiende alemán y suizo alemán. Para una prédica en inglés, español,
francés u otro idioma, arranca con el Whisper general e indica el idioma:
```bash
npm start -- --model turbo --language en
```

## Guardar frases para entrenar (fase 2)

1. En el apuntador, con el motor **Whisper**, activa **Guardar para entrenamiento**
   (siempre con permiso de quien predica; se desactiva solo al recargar la página).
   Cada frase se guarda en `training-data/<fecha_hora>/` (audio WAV + texto). No va a git.
2. Abre **http://localhost:8765/corregir**: escucha cada frase, corrige el texto en
   **alemán estándar** y pulsa **Enter** (guarda y pasa a la siguiente).
   `Alt+R` repite el audio, `Alt+D` descarta (música, ruido, no se entiende), `Alt+Z` deshace.
   **Borrar sesión** elimina el audio y el texto de ese día (pide confirmarlo).
   Marca 1 de cada 5 cultos como **Prueba**: esos sirven para medir y nunca se entrenan.
3. Mide el acierto real (no carga el modelo):
   ```bash
   .venv/bin/python evaluate.py                 # % de error en directo y palabras que más falla
   .venv/bin/python evaluate.py --model <otro>  # comparar otro modelo con las sesiones de prueba
   .venv/bin/python evaluate.py --model suizo --vocab  # ¿ayuda --vocab? (más opciones abajo)
   ```
4. Cuando haya 10–20 h corregidas, exporta el conjunto para entrenar:
   ```bash
   python3 ../../tools/export_dataset.py        # -> data/dataset/train y data/dataset/test
   ```

## Modo idea (fase 3, experimental)

Un modelo de lenguaje **local** resume en una frase corta la idea de lo que se está diciendo,
teniendo en cuenta las frases anteriores. No sustituye a la traducción literal: va al lado.

1. Instala **Ollama** (gratis): https://ollama.com — y descarga un modelo pequeño (~3 GB):
   ```bash
   ollama pull gemma3:4b
   ```
   Importante: usa un modelo **sin razonamiento**. `qwen3:4b` «piensa en voz alta» en inglés
   antes de responder (probado: ~7 s por idea y sin respuesta útil); no sirve en directo.
2. Arranca el servidor como siempre. En el apuntador, **Ver:** «Traducción e idea» o «Solo ideas».
3. Mide en tu Mac cuánto tarda y qué escribe:
   ```bash
   .venv/bin/python bench_idea.py                     # con gemma3:4b
   .venv/bin/python bench_idea.py --model llama3.2:3b # comparar con otro sin razonamiento
   ```
   Por defecto compara dos formas: el modelo recibe **solo la traducción literal** (la opción por
   defecto del servidor) u **original + traducción literal** (`--idea-input ambos`).
   Resultado con gemma3:4b en un MacBook Air M3 (23.11.2026): «solo literal» acertó 7 de 8 sin
   inventar nada; «original + literal» 5 de 8 y se adelantó a una conclusión. Unos 4–5 s por idea;
   con el Mac caliente y Whisper a la vez, cuenta con más.
   Para usar otro modelo en directo: `python3 server.py --idea-model llama3.2:3b`.

Cosas a saber:
- Funciona con los dos motores de voz (Chrome y Whisper) y con alemán, francés e inglés.
- Es **más lento** que la traducción literal (en un M3 de 16 GB, del orden de 1–3 s por idea; mídelo).
  Si llegan frases mientras piensa, las agrupa en la siguiente idea: nunca se forma cola.
- En un Mac de 16 GB compite con Whisper por la memoria y la gráfica. Si aparece «Whisper va lento»,
  vuelve a la vista «Traducción».
- Puede equivocarse o simplificar de más: es una ayuda, no una fuente. Pruébalo antes de usarlo un domingo.

## Rendimiento y protección

- El servidor guarda un registro de rendimiento en `metrics/` (no va a git; desactivar con `--no-metrics`).
  `.venv/bin/python report.py` lo resume por tramos de 10 minutos y avisa si el Mac se fue calentando.
- **Protección:** si Whisper tarda más de 2 s por paso de forma sostenida, el modo idea se pausa solo
  («⏸ Ideas en pausa») y se reanuda cuando el Mac se recupera. Cambiar el umbral: `--idea-pause 3`.

## Configuración recomendada (medida el 23.11.2026 en un MacBook Air M3, 16 GB)

| Motor | Tiempo por frase | Acierto |
|---|---|---|
| **PyTorch + modelo suizo (por defecto)** | **~1,7 s** | **el mejor** |
| MLX + modelo suizo | ~2,0 s | igual |
| MLX + modelo suizo + contexto corto | ~1,3 s | peor (palabras cambiadas, frases duplicadas) |
| MLX + turbo normal + contexto corto | ~0,7 s | bastante peor (mezcla idiomas) |

Conclusión: en este Mac se queda **PyTorch + modelo suizo**. El texto provisional está **desactivado por
defecto** (duplicaba el trabajo y el Mac se quedaba atrás); cada frase aparece entera ~2 s después de decirse.
En un Mac más potente se puede activar: `npm start -- --partial-every 1`.

## Motor MLX (más rápido en Mac) — opcional, en pruebas

El motor actual (PyTorch) es el más lento en Mac: en comparativas públicas con el mismo modelo,
MLX (el sistema de Apple para sus chips) fue varias veces más rápido. En nuestra prueba de 17 min,
PyTorch tardó ~2,3 s por paso en un MacBook Air M3: demasiado.

**Probar en 2 comandos** (desde la carpeta principal del proyecto):
```bash
npm run setup:mlx   # 1. instala MLX y convierte el modelo suizo (una vez, ~5 min)
npm run bench       # 2. compara los motores con el mismo audio
```
`npm run bench` no necesita que prepares nada: usa las frases guardadas para entrenamiento o, si no
hay, genera frases de prédica en alemán con la voz del Mac (sirve para medir la velocidad).
Con una grabación propia (cualquier formato): `cd apps/whisper-server && .venv/bin/python bench_asr.py --audio grabacion.m4a`.

Si MLX gana, úsalo en directo:  `npm start -- --engine mlx`

**Contexto corto (experimental, `--audio-ctx auto`)**: Whisper siempre procesa bloques de 30 s, aunque la
frase dure 5 s (el resto es silencio de relleno). Con `auto` solo procesa la duración real + 1 s: mucho
menos cálculo. Puede afectar al acierto: `npm run bench` lo compara (filas «turbo-corto» y «swiss-corto»).
En directo: `npm start -- --engine mlx --audio-ctx auto`.

Sin convertir nada también puedes probar el Whisper turbo **normal** (entiende suizo alemán y escribe
alemán estándar, aunque acierta menos que el ajustado): `npm start -- --engine mlx --model turbo`.

Para medir el acierto (no solo la velocidad) con frases corregidas:
`.venv/bin/python evaluate.py --engine mlx --model Flurin17/whisper-large-v3-turbo-swiss-german`

PyTorch sigue siendo el motor por defecto hasta que MLX se valide en vuestro Mac.
