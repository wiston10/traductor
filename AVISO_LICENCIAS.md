# Licencias de lo que usa el proyecto

El proyecto se usa **sin ánimo de lucro**. Dos de los modelos solo permiten uso **no comercial**:
por eso este proyecto **no se puede vender ni ofrecer como servicio de pago** mientras los use.

| Pieza | Para qué | Licencia | Comercial |
|---|---|---|---|
| [Flurin17/whisper-large-v3-turbo-swiss-german](https://huggingface.co/Flurin17/whisper-large-v3-turbo-swiss-german) | Transcribir suizo alemán | CC BY-NC 4.0 | No |
| [openai/whisper-large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo) | Transcribir otros idiomas | MIT | Sí |
| [facebook/nllb-200-distilled-600M](https://huggingface.co/facebook/nllb-200-distilled-600M) | Traducir entre 15 idiomas | CC BY-NC 4.0 | No |
| Ollama (opcional) | Ejecutar los dos modelos siguientes | MIT | Sí |
| gemma3:4b (opcional) | Modo idea | Condiciones de uso de Gemma (Google) | Con condiciones: leerlas |
| TranslateGemma (opcional) | Traducir 2 o 3 idiomas (`--llm-langs`) | Condiciones de uso de Gemma (Google) | Con condiciones: leerlas |
| PyTorch | Ejecutar Whisper | BSD-3-Clause | Sí |
| transformers | Cargar Whisper | Apache 2.0 | Sí |
| CTranslate2 | Ejecutar NLLB | MIT | Sí |
| sentencepiece | Trocear el texto para NLLB | Apache 2.0 | Sí |
| MLX y mlx-whisper (opcional) | Whisper en el chip de Apple | MIT | Sí |
| aiohttp | Servidor local | Apache 2.0 y MIT | Sí |
| NumPy | Cálculo con el audio | BSD-3-Clause | Sí |
| segno | Código QR de la sala | BSD-3-Clause | Sí |
| [lucide](https://lucide.dev) | Iconos de las páginas | ISC | Sí |
| Glosario bíblico (`apps/web/glossary/`) | Términos fijos | Generado de Biblias de dominio público (Elberfelder 1905, Crampon 1923, ASV 1901, Reina-Valera 1909) | Sí |

Si algún día hiciera falta uso comercial: Whisper general (MIT) en lugar del suizo, y
MADLAD-400 (Apache 2.0) en lugar de NLLB. Hay que volver a medir la calidad.

Sobre Gemma: no son licencias de código abierto; incluyen una lista de usos prohibidos que hay que
respetar y transmitir si se redistribuye el modelo (https://ai.google.dev/gemma/terms).

**Código de este repositorio:** licencia pendiente de decidir. Mientras no haya un archivo `LICENSE`,
aunque el repositorio sea público nadie tiene permiso para reutilizarlo.
No se ha copiado código de otros proyectos (p. ej. Barnaba, AGPL): solo ideas.
