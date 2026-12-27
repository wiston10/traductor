# Opciones de la sala: las usan Traductor.command y el arranque automático (tools/mac/servicio.sh).
# Frases más enteras, algo más tarde: trozos de 5 a 12 s y hasta 5 s de espera por si la frase sigue.
# --voz azure y --traducir-con azure envían a Microsoft el TEXTO de la prédica (nunca el audio).
# Para que no salga nada: --voz off --traducir-con mac
OPCIONES=(--host 0.0.0.0 --min-seg 5 --max-seg 12 --silence 0.8 --unir-frases 5 --voz azure --traducir-con azure)
