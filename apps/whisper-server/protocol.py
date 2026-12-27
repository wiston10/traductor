"""
Formato de los mensajes entre el servidor y las páginas (versión 1).

Cada mensaje lleva "v" (versión). Las frases definitivas llevan "seq": un número que
crece de 1 en 1 por conexión, y su traducción llega después con el MISMO "seq".
Así la página sabe qué traducción va con qué frase, y más adelante (salas con oyentes)
un móvil que se reconecta podrá pedir «lo que me falta desde el número N».

Servidor → página
  {"v":1,"type":"status","text":…,"level":"live|warn"}
  {"v":1,"type":"partial","text":…}
  {"v":1,"type":"final","seq":N,"text":…}
  {"v":1,"type":"translation","seq":N,"tr":{"es":…,"en":…},"ms":…}
       (sin "tr" y con "error": no se pudo traducir; si llega más tarde, vuelve a mandarse)
  {"v":1,"type":"config_ok","translate":["es",…],"engine":"nllb-ct2"|null,"src":"de","epoch":…}
  {"v":1,"type":"operator_busy"}         (otra página ya está transmitiendo; ver "takeover")
  {"v":1,"type":"operator_taken"}        (otra página tomó el control: esta se detiene)
  {"v":1,"type":"health","level":"ok|warn|alert","text":…,"items":[{"id","level","text"}]}
       (cada 5 s: también es el latido con el que la página sabe que el servidor sigue ahí)
  {"v":1,"type":"saved","count":…,"minutes":…,"session":…}
  {"v":1,"type":"flushed"}

  {"v":1,"type":"room","listeners":N,"langs":{"es":3,…}}     (cuántos móviles escuchan)

Página → servidor
  {"type":"config","save":bool,"src":"de-CH","targets":["es",…],
   "client":…, "takeover":bool,          (quién es esta página; tomar el control a otra)
   "epoch":…, "since":N,                 (al reconectar: qué frases ya tiene)
   "glossary":{"de>es":{"Pfarrei":"parroquia"}}, "builtin":bool}     (términos propios)
  {"type":"flush"}
  (audio: mensajes binarios PCM int16, 16 kHz, mono)

Móvil del oyente  (/ws/oyente)
  móvil → servidor:
    {"type":"hello","pin":"1234"|"token":…,"device":…,"lang":"es","epoch":…,"since":N}
    {"type":"lang","lang":"en"}
  servidor → móvil:
    {"v":1,"type":"welcome","epoch":…,"lang":"es","src":"de","token":…,"state":"live|waiting"}
    {"v":1,"type":"line","seq":N,"text":…,"lang":"es","orig":…,"pending":bool}
        (la misma frase puede llegar dos veces: primero pendiente, luego traducida)
        ("failed":true = sin traducir: el texto es el original; puede llegar la traducción después)
    {"v":1,"type":"notice","code":"unserved"}   (demasiados idiomas a la vez: verá el original)
    {"v":1,"type":"reset","lang":"en"}      (cambió de idioma: se vuelve a llenar)
    {"v":1,"type":"state","state":"live|waiting|ended"}      (también cada 10 s, como latido)
    {"v":1,"type":"error","code":"pin|wait|bad","text":…}
"""
from __future__ import annotations

import json

VERSION = 1


def _msg(kind: str, **fields) -> dict:
    return {"v": VERSION, "type": kind, **fields}


def status(text: str, level: str | None = None) -> dict:
    return _msg("status", text=text, **({"level": level} if level else {}))


def partial(text: str) -> dict:
    return _msg("partial", text=text)


def final(seq: int, text: str) -> dict:
    return _msg("final", seq=seq, text=text)


def translation(seq: int, tr: dict[str, str], seconds: float, error: str | None = None) -> dict:
    m = _msg("translation", seq=seq, tr=tr, ms=round(seconds * 1000))
    if error:
        m["error"] = error
    return m


def config_ok(targets: list[str], engine: str | None, src: str = "", epoch: str = "") -> dict:
    return _msg("config_ok", translate=targets, engine=engine, src=src, epoch=epoch)


def operator_busy() -> dict:
    return _msg("operator_busy")


def operator_taken() -> dict:
    return _msg("operator_taken")


def health(level: str, text: str, items: list[dict]) -> dict:
    return _msg("health", level=level, text=text, items=items)


def saved(count: int, seconds: float, session: str) -> dict:
    return _msg("saved", count=count, minutes=round(seconds / 60, 1), session=session)


def flushed() -> dict:
    return _msg("flushed")


def room(listeners: int, langs: dict[str, int]) -> dict:
    return _msg("room", listeners=listeners, langs=langs)


def welcome(epoch: str, lang: str, src: str, token: str, state: str) -> dict:
    return _msg("welcome", epoch=epoch, lang=lang, src=src, token=token, state=state)


def line(seq: int, text: str, lang: str, orig: str = "", pending: bool = False, failed: bool = False) -> dict:
    m = _msg("line", seq=seq, text=text, lang=lang, orig=orig)
    if pending:
        m["pending"] = True
    if failed:
        m["failed"] = True
    return m


def voices(options: list[tuple[str, str, str]]) -> dict:
    """Voces naturales que este móvil puede elegir en su idioma: [id, nombre, región] (ninguna = solo las suyas)."""
    return _msg("voices", voices=[list(o) for o in options])


def audio(seq: int, voice: str) -> dict:
    """El audio de una frase: dónde está, o "" si la tiene que leer el móvil."""
    return _msg("audio", seq=seq, voice=voice)


def notice(code: str) -> dict:
    return _msg("notice", code=code)


def reset(lang: str) -> dict:
    return _msg("reset", lang=lang)


def room_state(state: str) -> dict:
    return _msg("state", state=state)


def error(code: str, text: str) -> dict:
    return _msg("error", code=code, text=text)


def parse(raw: str) -> dict | None:
    """Mensaje de texto de la página → dict, o None si no es válido."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None
