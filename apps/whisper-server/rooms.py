"""
La sala del culto: reparte cada frase a los móviles, cada uno en su idioma.

  - El operador (la página del Mac) manda el audio; el servidor numera cada frase (seq).
  - Cada oyente elige su idioma. Solo se traducen los idiomas que alguien escucha.
  - Se guardan las últimas frases: un móvil que se reconecta recibe lo que se perdió.
  - Un solo socket por móvil: si el mismo móvil se conecta otra vez, se cierra el anterior.
  - Cada móvil tiene su propia cola: uno lento no retrasa a los demás.
  - Una frase que no se pudo traducir llega en el idioma original y marcada («sin traducir»);
    si la traducción llega más tarde, la sustituye.
  - Entrada con PIN (el QR lo lleva dentro). Después, el móvil guarda un pase firmado
    con un secreto propio del servidor (no con el PIN), válido unas horas.
  - El PIN y las últimas frases sobreviven a un reinicio (room_state.py) hasta «Terminar evento».

Sin dependencias de red: se prueba con funciones de envío falsas.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

import protocol as P
from cloud_voice import CloudVoice, active_voices
from room_state import KEEP_LINES, RoomStateFile
from supervise import supervise
from translate import ALL_LANGUAGES, MAX_TARGETS, TranslationService, clean_targets, short_code

log = logging.getLogger("whisper-server")

Send = Callable[[dict], Awaitable[None]]
HISTORY = 300            # frases guardadas para reconexiones
REPLAY_NEW = 6           # al entrar por primera vez: las últimas N frases, para tener contexto
TOKEN_HOURS = 6
PIN_TRIES = 8            # intentos de PIN fallidos por dirección cada 5 minutos
PIN_TRIES_TOTAL = 100    # y entre todas las direcciones (adivinar desde muchas a la vez)
PIN_WINDOW = 300
OUTBOX_MAX = HISTORY + 100   # mensajes en espera por móvil: más que eso, se corta y se reconecta solo
SEND_TIMEOUT = 10.0      # un móvil que no acepta datos en este tiempo se da por perdido
TRANSLATE_TIMEOUT = 15.0
BREAKER_FAILS = 3        # fallos seguidos del traductor → pausa
BREAKER_PAUSE = 60.0
BUSY_PENDING = 3         # frases en espera a partir de las que se deja de usar Ollama
DEGRADED_PENDING = 8     # y a partir de las que solo se traducen los idiomas con más oyentes
DEGRADED_LANGS = 3
STALE_S = 60.0           # con cola: una frase tan vieja ya no ayuda; se muestra sin traducir


def load_secret(path: Path) -> bytes:
    """Secreto del servidor para firmar los pases (se crea una vez; no va a git)."""
    try:
        data = path.read_bytes()
        if len(data) >= 32:
            return data
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    data = secrets.token_bytes(32)
    path.write_bytes(data)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return data


@dataclass
class Line:
    seq: int
    text: str                     # en el idioma de la prédica
    t: float                      # cuándo terminó la frase (para medir el retraso)
    tr: dict[str, str] = field(default_factory=dict)
    failed: set[str] = field(default_factory=set)    # idiomas en los que se mostró sin traducir
    t_first: float | None = None  # cuándo se dijo su primera palabra
    measured: bool = False        # su retraso ya se midió (o no se debe medir)


@dataclass
class Listener:
    device: str
    lang: str
    send: Send
    close: Callable[[], Awaitable[None]] | None = None
    voice: str = ""               # voz natural con la que escucha ("" = no escucha o usa la de su móvil)
    outbox: deque = field(default_factory=deque)
    lost: bool = False
    _task: asyncio.Task | None = None
    _closing: asyncio.Task | None = None

    def post(self, msg: dict) -> None:
        """Deja el mensaje en la cola de este móvil y vuelve enseguida."""
        if self.lost:
            return
        if len(self.outbox) >= OUTBOX_MAX:
            self._give_up("cola llena")
            return
        self.outbox.append(msg)
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._pump())

    async def _pump(self) -> None:
        while self.outbox and not self.lost:
            msg = self.outbox.popleft()
            try:
                await asyncio.wait_for(self.send(msg), SEND_TIMEOUT)
            except Exception as exc:  # noqa: BLE001  (un móvil que se fue no debe romper a los demás)
                self._give_up(type(exc).__name__)

    def _give_up(self, why: str) -> None:
        # Al cerrarse el socket, el móvil se reconecta solo y pide lo que le falta
        self.lost = True
        self.outbox.clear()
        log.info("Móvil sin respuesta (%s): se cierra su conexión", why)
        if self.close:
            self.hang_up()

    def hang_up(self) -> None:
        self._closing = asyncio.create_task(self._close_quietly())

    async def _close_quietly(self) -> None:
        try:
            await self.close()
        except Exception:  # noqa: BLE001
            pass


class Room:
    def __init__(self, src: str, pin: str | None = None, secret: bytes | None = None,
                 translator: TranslationService | None = None, history: int = HISTORY,
                 pin_digits: int = 4, state: RoomStateFile | None = None):
        self.src = short_code(src)
        self.fixed_pin = pin
        self.pin_digits = pin_digits
        self.secret = secret or secrets.token_bytes(32)
        self.cloud: CloudVoice | None = None      # voces naturales (set_cloud)
        self.translator = translator
        self.lines: deque[Line] = deque(maxlen=history)
        self.listeners: dict[str, Listener] = {}
        self.operator: Send | None = None
        self.operator_langs: list[str] = []
        self.queue: asyncio.Queue[int] = asyncio.Queue()
        self._queued: set[int] = set()
        self.pending = 0                          # traducciones encargadas y aún sin enviar
        self.on_latency: Callable[[float, int], None] | None = None
        self.on_total: Callable[[float], None] | None = None
        self.on_error: Callable[[str], None] | None = None
        self.translate_timeout = TRANSLATE_TIMEOUT
        self._tr_fails = 0
        self._tr_paused_until = 0.0
        self._fails: dict[str, list[float]] = {}
        self._worker: asyncio.Task | None = None
        self.bridge = None                       # bridge.Bridge: móviles conectados al hosting
        self.state = state
        self.restored = False
        self._saver: asyncio.Task | None = None
        self._telling: set[asyncio.Task] = set()
        self._new_event()
        if state:
            self._restore(state.load(self.src))

    def _new_event(self) -> None:
        self.pin = self.fixed_pin or f"{secrets.randbelow(10 ** self.pin_digits):0{self.pin_digits}d}"
        self.epoch = uuid.uuid4().hex[:12]        # identifica esta sala (este evento)
        self.seq = 0
        self.lines.clear()

    # ------------------------------------------------------------------ reinicios
    def _restore(self, data: dict | None) -> None:
        if not data or (self.fixed_pin and self.fixed_pin != data["pin"]) \
                or (not self.fixed_pin and len(data["pin"]) < self.pin_digits):
            return
        now = time.monotonic()
        self.pin, self.epoch, self.seq = data["pin"], data["epoch"], data["seq"]
        for ln in data["lines"]:
            try:
                self.lines.append(Line(int(ln["seq"]), str(ln["text"]), now,
                                       {str(k): str(v) for k, v in ln.get("tr", {}).items()},
                                       set(ln.get("failed", [])), measured=True))
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        self.restored = True
        log.info("Sala recuperada tras el reinicio: mismo PIN y %d frases recientes", len(self.lines))

    def snapshot(self) -> dict:
        return {"src": self.src, "pin": self.pin, "epoch": self.epoch, "seq": self.seq,
                "lines": [{"seq": ln.seq, "text": ln.text, "tr": dict(ln.tr), "failed": sorted(ln.failed)}
                          for ln in list(self.lines)[-KEEP_LINES:]]}

    def _changed(self) -> None:
        """Guarda la sala dentro de un momento (varios cambios seguidos, una sola escritura)."""
        if self.state and (self._saver is None or self._saver.done()):
            self._saver = asyncio.create_task(self._save_soon())

    async def _save_soon(self, wait: float = 0.5) -> None:
        await asyncio.sleep(wait)
        epoch, data = self.epoch, self.snapshot()
        await asyncio.to_thread(self.state.save, data)
        if self.epoch != epoch:                   # el evento terminó mientras se escribía
            await asyncio.to_thread(self.state.save, self.snapshot())

    # ------------------------------------------------------------------ acceso
    def _pin_tag(self) -> str:
        return hmac.new(self.secret, f"pin:{self.pin}:{self.epoch}".encode(), hashlib.sha256).hexdigest()[:8]

    def make_token(self, now: float | None = None) -> str:
        exp = int((now or time.time()) + TOKEN_HOURS * 3600)
        body = f"{exp}.{self._pin_tag()}"
        sig = hmac.new(self.secret, body.encode(), hashlib.sha256).hexdigest()[:32]
        return f"{body}.{sig}"

    def token_ok(self, token: str, now: float | None = None) -> bool:
        try:
            exp, tag, sig = str(token).split(".")
            body = f"{exp}.{tag}"
            good = hmac.new(self.secret, body.encode(), hashlib.sha256).hexdigest()[:32]
            return (hmac.compare_digest(sig.encode(), good.encode()) and tag == self._pin_tag()
                    and int(exp) > (now or time.time()))
        except (ValueError, AttributeError):
            return False

    def check_pin(self, pin: str, who: str, now: float | None = None) -> bool | None:
        """True = correcto · False = incorrecto · None = demasiados intentos (esperar)."""
        now = now or time.time()
        for k in list(self._fails):               # fuera los intentos de hace más de 5 minutos
            self._fails[k] = [t for t in self._fails[k] if now - t < PIN_WINDOW]
            if not self._fails[k]:
                del self._fails[k]
        fails = self._fails.get(who, [])
        if len(fails) >= PIN_TRIES or sum(map(len, self._fails.values())) >= PIN_TRIES_TOTAL:
            return None
        if hmac.compare_digest(str(pin).strip().encode(), self.pin.encode()):
            self._fails.pop(who, None)
            return True
        self._fails[who] = fails + [now]
        return False

    # ------------------------------------------------------------------ idiomas
    def _by_lang(self) -> dict[str, int]:
        by_lang: dict[str, int] = {}
        for l in self.listeners.values():
            by_lang[l.lang] = by_lang.get(l.lang, 0) + 1
        if self.bridge:
            for k, v in self.bridge.langs.items():
                by_lang[k] = by_lang.get(k, 0) + v
        return by_lang

    def _wanted(self) -> list[str]:
        """Idiomas pedidos: primero el del operador, después por número de oyentes."""
        counts = self._by_lang()
        return list(self.operator_langs) + sorted(counts, key=lambda k: -counts[k])

    def active_langs(self) -> list[str]:
        return clean_targets(self._wanted(), self.src)

    def served(self, lang: str) -> bool:
        """¿Este idioma se traduce? (como mucho 15 a la vez, y solo si hay traductor)"""
        return lang == self.src or (self.translator is not None and lang in self.active_langs())

    def stats(self) -> dict:
        n = len(self.listeners) + (self.bridge.listeners if self.bridge else 0)
        by_lang = self._by_lang()
        active = self.active_langs()
        return {"listeners": n, "langs": dict(sorted(by_lang.items())),
                "unserved": sorted(k for k in by_lang if k != self.src and k not in active),
                "max_langs": MAX_TARGETS,
                "operator": self.operator is not None, "seq": self.seq, "pin": self.pin,
                "translate": self.translator.name if self.translator else None}

    async def _notify_operator(self) -> None:
        if self.operator:
            s = self.stats()
            await self._safe(self.operator, P.room(s["listeners"], s["langs"]))

    # ------------------------------------------------------------------ operador
    async def set_operator(self, send: Send | None, langs: list[str] | None = None) -> None:
        self.operator = send
        self.operator_langs = clean_targets(langs or [], self.src) if self.translator else []
        self.beat()
        if self.bridge:
            self.bridge.poke()
        await self._notify_operator()
        await self._let_send()

    def beat(self) -> None:
        """El estado, a todos. También sirve de latido: un móvil que no recibe nada se reconecta."""
        msg = P.room_state("live" if self.operator else "waiting")
        for l in list(self.listeners.values()):
            l.post(msg)

    # ------------------------------------------------------------------ oyentes
    def set_cloud(self, cloud: CloudVoice | None) -> None:
        self.cloud = cloud
        if cloud:
            cloud.on_change = self._voices_changed

    def _voices_changed(self) -> None:
        for l in list(self.listeners.values()):
            l.post(P.voices(self.cloud.voices(l.lang)))

    def listen(self, device: str, on: bool, voice: str) -> None:
        l = self.listeners.get(device)
        if l:
            l.voice = voice if on and self.cloud and self.cloud.valid(l.lang, voice) else ""

    def _post_line(self, l: Listener, line: Line, new: bool = True) -> None:
        """Manda la frase y, si este móvil escucha con una voz natural, encarga su audio (solo lo nuevo)."""
        msg = self._line_msg(line, l.lang)
        if self.cloud and l.voice and not msg.get("pending") and not msg.get("failed"):
            wanted = [(o.lang, o.voice) for o in self.listeners.values() if o.voice]
            voice = active_voices(wanted).get((l.lang, l.voice), "")
            if voice:
                state = self.cloud.request(line.seq, l.lang, voice, msg["text"],
                                           lambda audio_id: l.post(P.audio(line.seq, audio_id)), start=new)
                if state:
                    msg["voice"] = state
        l.post(msg)

    def _text_for(self, line: Line, lang: str) -> str | None:
        return line.text if lang == self.src else line.tr.get(lang)

    def _line_msg(self, line: Line, lang: str) -> dict:
        text = self._text_for(line, lang)
        if text is not None:
            return P.line(line.seq, text, lang, orig=line.text)
        if lang in line.failed or not self.served(lang):
            return P.line(line.seq, line.text, lang, orig=line.text, failed=True)
        return P.line(line.seq, "", lang, orig=line.text, pending=True)

    async def add_listener(self, listener: Listener, since: int | None = None,
                           epoch: str | None = None) -> None:
        old = self.listeners.get(listener.device)
        if old:                                     # el mismo móvil otra vez: fuera el socket viejo
            old.lost = True
            if old.close:
                try:
                    await old.close()
                except Exception:  # noqa: BLE001
                    pass
        listener.lang = self._lang_ok(listener.lang)
        self.listeners[listener.device] = listener
        listener.post(P.welcome(self.epoch, listener.lang, self.src, self.make_token(),
                                "live" if self.operator else "waiting"))
        if self.cloud:
            listener.post(P.voices(self.cloud.voices(listener.lang)))
        if epoch == self.epoch and since is not None:
            replay = [ln for ln in self.lines if ln.seq > since]
        else:
            replay = list(self.lines)[-REPLAY_NEW:]
        self._show_lines(listener, replay)
        await self._notify_operator()
        await self._let_send()

    async def remove_listener(self, device: str, listener: Listener | None = None) -> None:
        current = self.listeners.get(device)
        if current is not None and (listener is None or current is listener):
            del self.listeners[device]
            await self._notify_operator()

    def _lang_ok(self, lang: str) -> str:
        lang = short_code(lang)
        return lang if lang in ALL_LANGUAGES else "es"

    async def change_lang(self, device: str, lang: str) -> None:
        l = self.listeners.get(device)
        if not l:
            return
        l.lang, l.voice = self._lang_ok(lang), ""         # la voz era del otro idioma: el móvil dirá la nueva
        l.post(P.reset(l.lang))
        if self.cloud:
            l.post(P.voices(self.cloud.voices(l.lang)))
        self._show_lines(l, list(self.lines)[-REPLAY_NEW:])
        await self._notify_operator()
        await self._let_send()

    def _show_lines(self, l: Listener, lines: list[Line]) -> None:
        """Manda estas frases a un móvil y encarga las que aún no existen en su idioma."""
        if not self.served(l.lang):
            l.post(P.notice("unserved"))
        for ln in lines:
            self._post_line(l, ln, new=False)
        for ln in lines[-REPLAY_NEW:]:
            if self._text_for(ln, l.lang) is None and self.served(l.lang):
                self._enqueue(ln.seq)

    async def remote_langs_changed(self, new_langs: list[str]) -> None:
        """Un móvil del hosting eligió un idioma nuevo: traducir también las frases recientes."""
        if not self.translator:
            return
        for ln in list(self.lines)[-REPLAY_NEW:]:
            if any(self._text_for(ln, lang) is None for lang in new_langs if self.served(lang)):
                self._enqueue(ln.seq)
        await self._notify_operator()

    @staticmethod
    async def _let_send() -> None:
        """Deja que las colas de los móviles empiecen a enviar (sin esperar a ninguno)."""
        await asyncio.sleep(0)

    # ------------------------------------------------------------------ frases
    def _enqueue(self, seq: int) -> None:
        if self.translator and seq not in self._queued:
            self._queued.add(seq)
            self.pending += 1
            self.queue.put_nowait(seq)

    async def publish_final(self, text: str, t_end: float | None = None, t_first: float | None = None) -> int:
        """Una frase definitiva: se numera, se reparte y se encarga su traducción."""
        self.seq += 1
        line = Line(self.seq, text, t_end or time.monotonic(), t_first=t_first)
        self.lines.append(line)
        if self.bridge:
            self.bridge.line_changed(line.seq)
        for l in list(self.listeners.values()):
            self._post_line(l, line)
        if self.translator and self.active_langs():
            self._enqueue(line.seq)
        self._changed()
        await self._let_send()
        return line.seq

    def _find(self, seq: int) -> Line | None:
        for ln in reversed(self.lines):
            if ln.seq == seq:
                return ln
        return None

    def lines_since(self, seq: int) -> list[Line]:
        return [ln for ln in self.lines if ln.seq > seq]

    @property
    def translation_paused(self) -> bool:
        return time.monotonic() < self._tr_paused_until

    async def translate_one(self, seq: int) -> None:
        line = self._find(seq)
        if not line or not self.translator:
            return
        targets = [t for t in self.active_langs() if t not in line.tr]
        if not targets:
            return
        if self.translator.state == "loading":    # el original ya; translator_ready() lo encarga otra vez
            await self._translation_failed(line, targets, "el traductor se está cargando", count=False)
            return
        waiting = self.pending - 1
        if self.translation_paused or (waiting > 2 and time.monotonic() - line.t > STALE_S):
            await self._translation_failed(line, targets, "traducción en pausa")
            return
        if waiting > DEGRADED_PENDING:            # el Mac no llega: primero lo que lee más gente
            keep = [t for t in targets if t in self.operator_langs]
            keep += [t for t in targets if t not in keep][:DEGRADED_LANGS]
            left_out = [t for t in targets if t not in keep]
            if left_out:
                await self._translation_failed(line, left_out, "", tell_operator=False)
            targets = keep
        self.translator.busy = waiting > BUSY_PENDING
        error = ""
        for _attempt in range(2):                 # un reintento: muchos fallos son pasajeros
            missing = [t for t in targets if t not in line.tr]
            if not missing:
                break
            try:
                await self.translator.translate(line.text, self.src, missing, timeout=self.translate_timeout,
                                                on_result=lambda res, took: self._translated(line, res, took))
            except asyncio.TimeoutError:
                error = f"tardó más de {self.translate_timeout:g} s"
                log.warning("La traducción de la frase %d %s", seq, error)
                break                             # repetir una espera tan larga solo retrasa las siguientes
            except Exception as exc:  # noqa: BLE001
                error = str(exc)[:200] or type(exc).__name__
                log.warning("Error al traducir la frase %d: %s", seq, error)
        missing = [t for t in targets if t not in line.tr]
        if missing:
            self._tr_fails += 1
            if self._tr_fails >= BREAKER_FAILS:
                self._tr_fails = 0
                self._tr_paused_until = time.monotonic() + BREAKER_PAUSE
                log.error("El traductor falla seguido: pausa de %d s", BREAKER_PAUSE)
            await self._translation_failed(line, missing, error or "sin resultado")
            return
        self._tr_fails = 0
        if not line.measured:                     # solo la primera vez (no al añadir un idioma después)
            line.measured = True
            if self.on_latency:
                self.on_latency(time.monotonic() - line.t, len(targets))
            if self.on_total and line.t_first is not None:
                self.on_total(time.monotonic() - line.t_first)

    def _translated(self, line: Line, result: dict[str, str], took: float) -> None:
        """Llega la traducción a uno o varios idiomas (quizá tarde): se reparte ya."""
        result = {k: v for k, v in result.items() if v}
        if not result or line not in self.lines:
            return
        line.tr.update(result)
        line.failed.difference_update(result)
        if self.bridge:
            self.bridge.line_changed(line.seq)
        mine = {k: v for k, v in result.items() if k in self.operator_langs}
        if self.operator and mine:
            self._tell(P.translation(line.seq, mine, took))
        for l in list(self.listeners.values()):
            if l.lang in result:
                self._post_line(l, line)
        self._changed()

    def _tell(self, msg: dict) -> None:
        """Mensaje al operador sin esperar, en orden."""
        send = self.operator
        if send:
            task = asyncio.create_task(self._safe(send, msg))
            self._telling.add(task)
            task.add_done_callback(self._telling.discard)

    async def _translation_failed(self, line: Line, targets: list[str], error: str,
                                  tell_operator: bool = True, count: bool = True) -> None:
        """Nadie se queda mirando «…»: se muestra el original, marcado como «sin traducir»."""
        line.failed.update(targets)
        if self.bridge:
            self.bridge.line_changed(line.seq)
        for l in list(self.listeners.values()):
            if l.lang in targets:
                l.post(self._line_msg(line, l.lang))
        if self.on_error and error and count:
            self.on_error("traducción")
        if self.operator and tell_operator and any(t in self.operator_langs for t in targets):
            await self._safe(self.operator, P.translation(line.seq, {}, 0, error=error))
        self._changed()
        await self._let_send()

    def translator_ready(self) -> None:
        """El traductor terminó de cargar: traducir lo que se dijo mientras tanto."""
        for ln in self.lines:
            if ln.failed - set(ln.tr):
                self._enqueue(ln.seq)

    async def worker(self) -> None:
        """Traduce en orden; la transcripción nunca espera por esto."""
        while True:
            seq = await self.queue.get()
            self._queued.discard(seq)
            try:
                await self.translate_one(seq)
            finally:
                self.pending -= 1

    def start(self) -> None:
        if self.translator and self._worker is None:
            self._worker = asyncio.create_task(supervise("traducción", self.worker))
        if self.restored and self.bridge:
            for ln in self.lines:
                self.bridge.line_changed(ln.seq)
        self._changed()                           # el PIN se recuerda desde el principio: el QR ya puede estar proyectado

    async def stop(self) -> None:
        if self._worker:
            self._worker.cancel()
            self._worker = None
        if self._saver and not self._saver.done():
            self._saver.cancel()
        if self.state:                            # último guardado: un reinicio sigue donde estaba
            self.state.save(self.snapshot())

    async def end_event(self) -> None:
        """«Terminar evento»: PIN nuevo, pases viejos sin valor y ninguna frase en memoria ni en disco."""
        for l in list(self.listeners.values()):
            l.post(P.room_state("ended"))
        await self._let_send()
        for l in list(self.listeners.values()):
            if l.close:
                l.hang_up()
        self.listeners.clear()
        while not self.queue.empty():
            self.queue.get_nowait()
            self.pending -= 1
        self._queued.clear()
        if self.cloud:
            self.cloud.clear()
        self._new_event()
        if self.state:
            self.state.delete()                   # las frases, fuera del disco ya
            self._changed()                       # y se anota el PIN nuevo (sin ninguna frase)
        if self.bridge:
            self.bridge.end_event()

    async def wait_translations(self, seconds: float = 8.0) -> None:
        end = time.monotonic() + seconds
        while self.pending > 0 and time.monotonic() < end:
            await asyncio.sleep(0.05)
        await asyncio.sleep(0)

    @staticmethod
    async def _safe(send: Send, msg: dict) -> None:
        try:
            await asyncio.wait_for(send(msg), SEND_TIMEOUT)
        except Exception:  # noqa: BLE001
            pass
