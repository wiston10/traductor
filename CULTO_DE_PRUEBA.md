# Culto de prueba (modo sombra) — lista de comprobación

El intérprete trabaja **como siempre**. Otra persona usa la herramienta a su lado y observa.
La herramienta **no** debe ser imprescindible: si falla, nadie lo nota.

## Día antes
- [ ] Pedir permiso a quien predica para guardar el audio (solo si se va a usar «Guardar para entrenamiento»).
- [ ] Ollama instalado y modelo descargado: `ollama pull gemma3:4b`.
- [ ] `npm run check`: todo en verde (o avisos que se entienden).
- [ ] Prueba rápida en casa: `npm start`, abrir http://localhost:8765, 2 minutos con un vídeo de YouTube.

## 30 minutos antes
- [ ] Mac **enchufado**, sobre una superficie dura y fresca (no sobre tela). Cerrar programas que no se usen.
- [ ] Abrir **Ollama**.
- [ ] Doble clic en **`Traductor.command`** (arranca también la sala y abre Chrome).
- [ ] **Comprobar que todo está listo** (debajo de «Empezar»): habla unos segundos; mira micrófono, voz, traducción,
      móviles, memoria y disco.
- [ ] Chrome: **http://localhost:8765**
  - Idiomas: **Alemán (Suiza)** → **Español**
  - Audio: **De la transmisión** o **Micrófono**
  - En **Ajustes**: Voz **En este ordenador (Whisper, privado)** · Ver **Traducción e idea** · Línea guía activada
  - (opcional, con permiso) **Ajustes → Guardar para entrenamiento**
  - Ya en directo, en la barra: Lectura ~170 pal/min
- [ ] Prueba de 1 minuto con el audio real (alabanza o anuncios): aparece texto y traducción.

### Si se prueba también la sala de móviles (paso 5)
- [ ] La primera vez, macOS pregunta si Python puede aceptar conexiones: **Permitir**.
- [ ] Mac y móviles en la **misma Wi-Fi** (la de invitados a veces aísla los aparatos entre sí: probar antes).
- [ ] Abrir **http://localhost:8765/sala** y proyectar o imprimir el QR.
- [ ] Al menos un **iPhone** y un **Android**, en idiomas distintos. Probar: bloquear la pantalla 1 minuto y
      volver (debe recuperar las frases perdidas), cambiar de idioma, agrandar la letra.
- [ ] Objetivo: 20 móviles a la vez.

### Ensayar una avería (una vez, sin público)
- [ ] En un iPhone y en un Android, con auriculares: tocar **Escuchar**, oír varias frases seguidas, cambiar de voz y de idioma, y
      bloquear y desbloquear la pantalla. Apuntar qué idiomas no tienen voz.
- [ ] Con todo en marcha, cerrar la ventana de `Traductor.command` y volver a abrirla: la página y los móviles
      deben volver solos, con el mismo PIN.

## Durante el culto — apuntar solo esto
| Hora | Qué pasó |
|---|---|
| | Idea que dice algo que el predicador **no** dijo (copiar la idea) |
| | El semáforo se pone naranja o rojo (copiar el texto) |
| | Frases marcadas «sin traducir» |
| | Un móvil que se queda atrás, no reconecta o muestra «…» mucho rato (anotar modelo e idioma) |
| | Cualquier otra cosa rara |

(Tiempos, pausas y lentitud **se registran solos**: no hace falta apuntarlos.)

## Después
0. En http://localhost:8765/sala, **Terminar evento**: borra las frases y crea un PIN nuevo.
1. Informe automático de rendimiento:
   ```bash
   cd ~/Documents/traductor/apps/whisper-server
   .venv/bin/python report.py
   ```
2. Si se guardaron frases: corregirlas en http://localhost:8765/corregir (marcar este culto como **Prueba**)
   y medir el acierto de Whisper:
   ```bash
   .venv/bin/python evaluate.py
   ```
3. Pregunta al intérprete (1–5): ¿le ayudó la traducción literal? ¿y las ideas? ¿qué cambiaría?
4. Comparte con el equipo de desarrollo: la salida de `report.py`, la de `evaluate.py`, las notas y la valoración.
