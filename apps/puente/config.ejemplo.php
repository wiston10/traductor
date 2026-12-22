<?php
// Copia este archivo como config.php y cambia la clave.
// La MISMA clave va en el Mac: archivo apps/whisper-server/.clave-puente (una sola línea).
// Crea una clave larga con, por ejemplo:  openssl rand -hex 24
define('PUENTE_CLAVE', 'CAMBIA-ESTA-CLAVE-POR-UNA-LARGA-Y-SECRETA');
// Opcional: guardar los datos fuera de la carpeta pública (quita las dos barras y pon tu ruta)
// define('PUENTE_DATOS', '/ruta/fuera/de/public_html/datos');
