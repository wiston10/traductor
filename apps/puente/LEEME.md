# Puente en el hosting

Los móviles entran por tu hosting (con su dirección fija y https). El Mac sigue haciendo
todo el trabajo (Whisper y traducción) y solo **envía el texto** al hosting. El Mac no
queda abierto a internet. Funciona en casi cualquier hosting con **PHP 7.4 o más nuevo**:
no hace falta Python, Node ni Docker.

## Instalar (una vez)

1. Crea una clave larga en el Mac (Terminal):
   ```bash
   openssl rand -hex 24 > apps/whisper-server/.clave-puente
   ```
   ```bash
   cat apps/whisper-server/.clave-puente
   ```
2. Copia `config.ejemplo.php` como `config.php` y pega esa clave entre las comillas.
3. Sube a tu hosting, por FTP o con el administrador de archivos, una carpeta (por ejemplo
   `traductor`) con: `api.php`, `index.html`, `config.php`, `.htaccess` y la carpeta `datos`
   (con su `.htaccess` dentro). La carpeta `datos` tiene que poder escribirse.
4. Abre `https://tu-web/traductor/` en el móvil: debe pedir el PIN.

## Si ya lo tenías instalado (antes de diciembre de 2026)

Vuelve a subir `api.php`, `index.html` y `.htaccess`. No cambies `config.php`. Actualiza a la vez el Mac.
Los datos ahora se guardan en archivos `.php` que desde fuera se ven vacíos; los `.json` antiguos se borran solos.

## Botón «Escuchar»

Si ya tenías el puente instalado, vuelve a subir `index.html`: los oyentes podrán escuchar la traducción con la voz
de su móvil. `api.php` y `config.php` no cambian.

## Usar en el culto

```bash
npm start -- --min-seg 5 --max-seg 12 --silence 0.8 --unir-frases 5 --puente https://tu-web/traductor/api.php
```

La página `http://localhost:8765/sala` muestra el QR con la dirección del hosting y el PIN (6 cifras).
Al acabar, pulsa allí **Terminar evento**: borra también lo que hay en el hosting.

## Qué guarda el hosting

En `datos/`: las últimas 200 frases con sus traducciones, qué idioma lee cada móvil (sin
nombres) y los intentos de PIN fallidos por dirección IP (dejan de contar a los 5 minutos). El PIN
se guarda cifrado con la clave. Las frases se borran con **Terminar evento** o, si nadie lo pulsa,
cuando un móvil pregunta pasadas 6 horas. Aunque el hosting use Nginx (no lee `.htaccess`), los datos
no se ven desde fuera; si aun así prefieres tener la carpeta fuera de la web: `define('PUENTE_DATOS', '/ruta/fuera/de/public_html/datos');`
en `config.php`.

## Retraso

Los móviles preguntan cada segundo: el texto llega, de media, medio segundo más tarde que
por la Wi-Fi de la iglesia. Con 50 móviles son unas 50 peticiones por segundo, pequeñas;
un hosting compartido normal lo aguanta, pero conviene probarlo antes de un culto.
