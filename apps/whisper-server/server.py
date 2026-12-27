#!/usr/bin/env python3
"""
Servidor local: reconocimiento de voz (Whisper) + traducción (NLLB) en este ordenador.

Recibe audio PCM 16 kHz (int16, mono) desde la página web por WebSocket, lo transcribe
con Whisper (por defecto el modelo ajustado a suizo alemán, que escribe en alemán estándar)
y, si está activada, traduce cada frase a los idiomas que pide la página.

Todo corre en este ordenador: gratis, sin claves y sin enviar audio a nadie.

Módulos:
  segmenter.py  corte del audio en frases (+ puerta de volumen)
  asr.py        motores Whisper (torch, mlx, simulado) y filtros del texto
  translate.py  traducción NLLB (+ Ollama opcional), glosario y frases fijas
  dialect.py    palabras de dialecto → alemán estándar (lista revisada a mano)
  rooms.py      la sala: reparte cada frase a los móviles, cada uno en su idioma
  room_state.py lo que sobrevive a un reinicio (PIN y últimas frases)
  asr_process.py  Whisper en su propio proceso: si se cuelga, se reinicia solo
  health.py     el semáforo: ¿va todo bien?
  net.py        qué páginas pueden conectarse
  pages.py      páginas y su política de seguridad
  protocol.py   formato de los mensajes (versión y número de secuencia)

Uso:
    python3 server.py                       # http://localhost:8765 (solo este ordenador)
    python3 server.py --host 0.0.0.0        # + móviles de la misma red Wi-Fi (sala con QR)
    python3 server.py --engine mock         # sin modelo (pruebas)
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import logging
import os
import re
import subprocess
import time
import weakref
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from aiohttp import WSCloseCode, WSMsgType, web

import cloud_translate
import cloud_voice
import protocol as P
import training_store as store
from asr import (DEFAULT_MODEL, MLX_SWISS_PATH, Transcriber, drop_reason, echoes_prompt,  # noqa: F401
                 is_hallucination, looks_broken, looks_like_list, make_transcriber, resolve_mlx_model,
                 should_drop, strip_prompt)
from dialect import Dialect
from health import Health
from idea import IdeaClient
from metrics import Metrics
from net import (client_address, host_allowed, host_name, is_local, is_public_path, lan_ip, origin_allowed,
                 same_origin)
from pages import add_security_headers, page_response
from room_state import RoomStateFile
from rooms import BUSY_PENDING, Listener, Room, load_secret
from segmenter import FRAME, SAMPLE_RATE, Segmenter  # noqa: F401
from sentences import PATIENCE, Builder
from supervise import supervise
from translate import ALL_LANGUAGES, TranslationService, clean_targets, lazy_backend, load_hybrid, short_code

HERE = Path(__file__).resolve().parent
log = logging.getLogger("whisper-server")


RESUME_GRACE = 20.0       # tras un corte, cuánto se espera a que la página del operador vuelva

# ---------------------------------------------------------------------------
# Una conexión de la página (el operador / intérprete que envía audio)
# ---------------------------------------------------------------------------
class Session:
    def __init__(self, app: web.Application, ws: web.WebSocketResponse):
        args = app["args"]
        self.app, self.ws, self.args = app, ws, args
        self.transcriber = app["transcriber"]
        self.translator: TranslationService | None = app["translator"]
        self.room: Room = app["room"]
        self.dialect: Dialect = app["dialect"]
        self.metrics: Metrics = app["metrics"]
        self.health: Health = app["health"]
        self.seg = Segmenter(args.partial_every, args.silence, args.max_seg, args.gate_db, args.min_seg)
        self.closed = asyncio.Event()
        self.active = False                           # ya es la página que transmite
        self.client = ""                              # qué página es (para reconocerla si se reconecta)
        self.recorder: store.Recorder | None = None   # solo si la página activa «Guardar para entrenamiento»
        self.src = short_code(args.language)
        self.targets: list[str] = []
        self.previous = ""                            # última frase (contexto para Whisper)
        self.builder = Builder(args.unir_frases, self.src)      # construye oraciones completas (--unir-frases)
        self.task: asyncio.Task | None = None
        self._lost_s = 0.0

    # --- envío ---
    async def send(self, msg: dict) -> None:
        if not self.ws.closed:
            await self.ws.send_str(json.dumps(msg, ensure_ascii=False))

    async def tell(self, msg: dict) -> None:
        """Como send, pero si la página se acaba de ir no pasa nada (la frase ya está en la sala)."""
        try:
            await self.send(msg)
        except (ConnectionError, RuntimeError):
            pass

    async def status(self, text: str, level: str | None = None) -> None:
        await self.tell(P.status(text, level))

    # --- quién transmite ---
    async def take_over(self, data: dict) -> bool:
        """Solo transmite una página a la vez. Devuelve False si otra lo está haciendo."""
        current: Session | None = self.app["live"].op
        # Una página antigua no dice quién es: se comporta como siempre (manda la última)
        self.client = str(data.get("client") or "")[:64]
        if current is not None and current is not self:
            same = bool(self.client) and current.client == self.client
            if not same and self.client and not current.ws.closed and not data.get("takeover"):
                await self.send(P.operator_busy())
                return False
            current.closed.set()
            current.active = False
            if same:
                self.app["spawn"](current.ws.close())
                # La misma página tras un corte: sigue con el audio que quedaba a medias
                self.seg, self.recorder, self.previous = current.seg, current.recorder, current.previous
                self.builder = current.builder
                self.health.operator_reconnects += 1
                log.info("La página del operador se reconectó")
            else:
                await current.tell(P.operator_taken())
                self.app["spawn"](current.finish())
        self.app["live"].op = self
        self.active = True
        return True

    # --- configuración que manda la página ---
    async def configure(self, data: dict) -> None:
        if not self.active and not await self.take_over(data):
            return
        if data.get("save") and self.recorder is None:
            self.recorder = store.Recorder(self.app["data_dir"])
            log.info("Guardando frases para entrenamiento en %s", self.app["data_dir"])
        elif not data.get("save"):
            self.recorder = None
        if data.get("src"):
            # El idioma que transcribe el modelo manda; la página se adapta (config_ok se lo dice)
            page_src = short_code(str(data["src"]))
            if page_src != self.src:
                log.warning("La página dice idioma «%s» pero Whisper transcribe «%s»: se traduce desde «%s»",
                            page_src, self.args.language, self.src)
        if self.translator and "glossary" in data:
            n = self.translator.glossary.set_user(data.get("glossary"), data.get("builtin", True) is not False)
            log.debug("Glosario propio: %d términos", n)
        self.targets = clean_targets(data.get("targets", []), self.src) if self.translator else []
        await self.room.set_operator(self.send, self.targets)
        await self.send(P.config_ok(self.targets, self.translator.name if self.translator else None,
                                    self.src, self.room.epoch))
        since = data.get("since")
        if isinstance(since, int) and data.get("epoch") == self.room.epoch:
            for ln in self.room.lines_since(since):          # lo que salió mientras no había conexión
                await self.send(P.final(ln.seq, ln.text))
                mine = {k: v for k, v in ln.tr.items() if k in self.targets}
                if mine:
                    await self.send(P.translation(ln.seq, mine, 0))
        await self.send(health_message(self.app))

    # --- guardar para entrenamiento ---
    async def keep(self, audio: np.ndarray, text: str) -> None:
        if self.recorder is None:
            return
        try:
            await asyncio.to_thread(self.recorder.save, audio, text)
            await self.tell(P.saved(self.recorder.count, self.recorder.seconds,
                                    self.recorder.dir.name if self.recorder.dir else ""))
        except Exception:  # noqa: BLE001
            self.health.error("guardar para entrenamiento")
            log.exception("No se pudo guardar la frase para entrenamiento")

    # --- una frase definitiva ---
    async def publish_final(self, audio: np.ndarray, raw: str, t_end: float | None = None,
                            t_first: float | None = None) -> None:
        text = self.dialect.apply(raw) if self.src == "de" else raw
        self.previous = text
        if self.args.unir_frases > 0:
            await self.publish_ready(self.builder.add(text, time.monotonic(), t_end, t_first))
            if self.builder.text:
                await self.tell(P.partial(self.builder.text))
        else:
            await self.publish_text(text, t_end, t_first)
        await self.keep(audio, raw)       # se guarda lo que oyó Whisper, sin retoques

    async def publish_ready(self, blocks: list[tuple]) -> None:
        for text, t_end, t_first in blocks:
            await self.publish_text(text, t_end, t_first)

    async def publish_text(self, text: str, t_end: float | None, t_first: float | None) -> None:
        # La sala numera la frase, la manda a los móviles y encarga sus traducciones
        seq = await self.room.publish_final(text, t_end, t_first)
        await self.tell(P.final(seq, text))

    # --- transcribir, con un reintento ---
    async def transcribe(self, audio: np.ndarray, final: bool) -> str:
        tries = 2 if final else 1
        for attempt in range(1, tries + 1):
            self.health.whisper_since = time.monotonic()
            try:
                return await self.transcriber.transcribe(audio, final=final, previous=self.previous)
            except Exception as exc:  # noqa: BLE001
                self.health.error("Whisper")
                self.metrics.log("whisper_error", attempt=attempt, error=type(exc).__name__)
                log.warning("Error al transcribir (intento %d de %d): %s", attempt, tries, exc)
                if attempt == tries:
                    raise
            finally:
                self.health.whisper_since = None
        return ""

    # --- bucle de corte y transcripción ---
    async def worker(self) -> None:
        while not self.closed.is_set():
            await asyncio.sleep(0.15)
            if self.active:
                await self.step()

    async def step(self) -> None:
        seg, tr = self.seg, self.transcriber
        if tr.state != "ready":
            try:
                await tr.ready()              # el audio se sigue guardando mientras carga
            except Exception:  # noqa: BLE001  (el semáforo ya dice qué pasa)
                await asyncio.sleep(1)
                return
        t_end = time.monotonic()
        kind, audio = seg.decide(t_end)
        t_first = t_end - seg.last_first_word if kind == "final" else None
        if seg.lost_s > self._lost_s:
            self._lost_s = seg.lost_s
            self.health.error("audio perdido por el atraso")
        if seg.speaking:
            self.health.voice(True)
        elif seg.idle:
            self.health.quiet()
        await self.publish_ready(self.builder.due(time.monotonic(), quiet=seg.idle))
        # Si el modelo está ocupado, un parcial se salta; un final espera.
        if kind is None or (kind == "partial" and tr.lock.locked()):
            return
        t0 = time.monotonic()
        try:
            text = await self.transcribe(audio, final=(kind == "final"))
        except Exception as exc:  # noqa: BLE001
            if kind == "final":
                log.error("Se perdió una frase de %.1f s: %s", len(audio) / SAMPLE_RATE, exc)
                self.health.phrase(dropped=True)
                await self.status("Whisper no pudo con una frase: se perdió", "warn")
                await self.keep(audio, "")
            return
        took = time.monotonic() - t0
        seg.note_cost(took)
        self.metrics.whisper_step(kind, len(audio) / SAMPLE_RATE, took)
        if kind == "final":
            self.health.whisper_step(took)
        log.debug("%s %.1fs audio en %.2fs: %s", kind, len(audio) / SAMPLE_RATE, took, text)
        reason = drop_reason(text, tr.prompt_text)
        if reason:
            if kind == "final":
                self.metrics.log("drop", reason=reason)
                self.health.phrase(dropped=True)
                await self.tell(P.partial(""))
            return
        if kind == "final":
            self.health.phrase(dropped=False)
            await self.publish_final(audio, text, t_end, t_first)
        elif text != seg.last_partial_text:
            seg.last_partial_text = text
            await self.tell(P.partial(text))

    def start(self) -> None:
        self.task = asyncio.create_task(
            supervise("transcripción", self.worker, lambda name, _exc: self.health.error(name)))

    async def finish(self) -> None:
        """Transcribe y publica lo que quedaba por decir (al parar o si la página no vuelve)."""
        self.closed.set()                         # el trabajador termina su frase y deja de cortar
        if self.task:
            await asyncio.wait({self.task})
        for audio in self.seg.flush_parts():
            try:
                text = await self.transcribe(audio, final=True)
                if not should_drop(text, self.transcriber.prompt_text):
                    await self.publish_final(audio, text)
            except Exception:  # noqa: BLE001
                log.exception("Error al transcribir lo pendiente")
        await self.publish_ready(self.builder.take())
        self.health.quiet()

    async def flush(self) -> None:
        await self.finish()
        await self.room.wait_translations()       # que salgan las traducciones pendientes
        await self.tell(P.flushed())
        await self.leave()

    async def leave(self) -> None:
        """Esta página ya no transmite."""
        self.active = False
        if self.app["live"].op is self:
            self.app["live"].op = None
            await self.room.set_operator(None)

    async def wait_for_return(self) -> None:
        """
        Conexión cortada sin haber pulsado «Parar»: se espera a que la página vuelva (reconecta
        sola). Los móviles no notan nada. Si no vuelve, se publica lo pendiente y se avisa.
        """
        await asyncio.sleep(self.app["live"].grace)
        if self.app["live"].op is self:
            log.info("La página del operador no volvió")
            await self.finish()
            await self.leave()


def health_message(app: web.Application) -> dict:
    op: Session | None = app["live"].op
    r = app["health"].report(transcriber=app["transcriber"], room=app["room"],
                             active=op is not None and not op.closed.is_set())
    return P.health(r["level"], r["text"], r["items"])


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    app = request.app
    if not origin_allowed(request.headers.get("Origin"), app["args"].allow_origin):
        log.warning("Conexión rechazada desde %s", request.headers.get("Origin"))
        raise web.HTTPForbidden(text="Origen no permitido")
    ws = web.WebSocketResponse(max_msg_size=4 * 1024 * 1024, heartbeat=20)
    await ws.prepare(request)
    app["sockets"].add(ws)
    log.info("Cliente conectado")
    s = Session(app, ws)
    s.start()
    stopped = False
    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                if s.active and len(msg.data) % 2 == 0:
                    s.seg.add(msg.data)
            elif msg.type == WSMsgType.TEXT:
                data = P.parse(msg.data)
                if data is None:
                    continue
                if data.get("type") == "config":
                    await s.configure(data)
                elif data.get("type") == "flush":
                    stopped = True
                    await s.flush()
            elif msg.type == WSMsgType.ERROR:
                break
    finally:
        s.closed.set()
        app["sockets"].discard(ws)
        if app["live"].op is s and not app["closing"].is_set():
            app["spawn"](s.leave() if stopped else s.wait_for_return())
        log.info("Cliente desconectado")
    return ws


# ---------------------------------------------------------------------------
# Móviles de los oyentes
# ---------------------------------------------------------------------------
DEVICE_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
FORWARD_HEADERS = ("X-Forwarded-For", "Forwarded", "X-Real-IP", "CF-Connecting-IP")


async def ws_listener(request: web.Request) -> web.WebSocketResponse:
    """Un móvil: entra con PIN (o con su pase), elige idioma y recibe las frases."""
    app = request.app
    room: Room = app["room"]
    origin = request.headers.get("Origin")
    if not (same_origin(origin, request.host) or origin_allowed(origin, app["args"].allow_origin)):
        raise web.HTTPForbidden(text="Origen no permitido")
    ws = web.WebSocketResponse(max_msg_size=8 * 1024, heartbeat=25)
    await ws.prepare(request)
    app["sockets"].add(ws)

    async def send(msg: dict) -> None:
        if not ws.closed:
            await ws.send_str(json.dumps(msg, ensure_ascii=False))

    try:
        first = await ws.receive(timeout=10)
    except asyncio.TimeoutError:
        await ws.close()
        return ws
    hello = P.parse(first.data) if first.type == WSMsgType.TEXT else None
    if not hello or hello.get("type") != "hello":
        await send(P.error("bad", "Mensaje no válido"))
        await ws.close()
        return ws
    if not room.token_ok(hello.get("token", "")):
        ok = room.check_pin(str(hello.get("pin", "")), client_address(request.remote, request.headers))
        if not ok:
            await send(P.error("wait" if ok is None else "pin",
                               "Demasiados intentos: espera unos minutos" if ok is None else "PIN incorrecto"))
            await ws.close()
            return ws
    device = str(hello.get("device", ""))
    if not DEVICE_RE.match(device):
        device = f"anon-{id(ws):x}"
    # Un móvil que se reconecta ocupa su propio sitio, no uno más
    if len(room.listeners) >= app["args"].max_listeners and device not in room.listeners:
        await send(P.error("full", "La sala está llena"))
        await ws.close()
        return ws
    since = hello.get("since")
    me = Listener(device=device, lang=str(hello.get("lang", "es")), send=send, close=ws.close)
    await room.add_listener(me, since if isinstance(since, int) else None, hello.get("epoch"))
    log.info("Oyente conectado (%s) · %d en la sala", me.lang, len(room.listeners))
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            data = P.parse(msg.data)
            if data and data.get("type") == "lang":
                await room.change_lang(device, str(data.get("lang", "")))
            elif data and data.get("type") == "listen":
                room.listen(device, data.get("on") is True, str(data.get("voice", "")))
    finally:
        await room.remove_listener(device, me)
        log.info("Oyente desconectado · %d en la sala", len(room.listeners))
    return ws


async def android_app(request: web.Request) -> web.StreamResponse:
    """La app de Android para instalar (la crea tools/android/apk.sh)."""
    apk = request.app["apk"]
    if not apk.is_file():
        raise web.HTTPNotFound(text="La app aún no está creada: bash tools/android/apk.sh")
    return web.FileResponse(apk, headers={"Content-Type": "application/vnd.android.package-archive",
                                          "Content-Disposition": 'attachment; filename="traductor.apk"'})


async def voice_audio(request: web.Request) -> web.Response:
    """El audio de una frase. Su dirección es secreta: solo la conocen los móviles que entraron en la sala."""
    cloud = request.app["room"].cloud
    data = cloud.audio.get(request.match_info["id"]) if cloud else None
    if data is None:
        raise web.HTTPNotFound()
    return web.Response(body=data, content_type="audio/mpeg", headers={"Cache-Control": "no-store"})


def public_url(app: web.Application) -> tuple[str, bool]:
    """Dirección que deben abrir los móviles, y si pueden llegar a ella."""
    args = app["args"]
    if args.public_url:
        return args.public_url.rstrip("/"), True
    if args.host in ("127.0.0.1", "localhost", "::1"):
        return f"http://localhost:{args.port}", False
    ip = lan_ip() if args.host in ("0.0.0.0", "::") else args.host
    return f"http://{ip or 'IP-DE-ESTE-MAC'}:{args.port}", bool(ip)


def join_url(app: web.Application) -> str:
    if app.get("bridge"):
        return f"{app['bridge'].base}/?pin={app['room'].pin}"
    base, _ = public_url(app)
    return f"{base}/oyente?pin={app['room'].pin}"


async def api_room(request: web.Request) -> web.Response:
    room: Room = request.app["room"]
    base, reachable = public_url(request.app)
    lan = base.removeprefix("http://") if reachable and base.startswith("http://") else ""
    bridge = request.app.get("bridge")
    azure = room.translator.backend if room.translator else None
    if bridge:
        base, reachable = bridge.base, True
    return web.json_response({**room.stats(), "url": join_url(request.app), "base": base,
                              "reachable": reachable,
                              "bridge": {"ok": bridge.ok, "url": bridge.base} if bridge else None,
                              "apk": f"http://{lan}/traductor.apk" if lan and request.app["apk"].is_file() else "",
                              "voice": room.cloud.stats() if room.cloud else None,
                              "azure": azure.stats() if isinstance(azure, cloud_translate.AzureBackend) else None,
                              "languages": {k: v[1] for k, v in ALL_LANGUAGES.items()}})


async def api_qr(request: web.Request) -> web.Response:
    try:
        import segno
    except ImportError:
        raise web.HTTPNotFound(text="Falta segno: .venv/bin/pip install -r requirements.txt")
    buf = io.BytesIO()
    segno.make(join_url(request.app), error="m").save(buf, kind="svg", scale=10, border=2)
    return web.Response(body=buf.getvalue(), content_type="image/svg+xml",
                        headers={"Cache-Control": "no-store"})


async def api_room_end(request: web.Request) -> web.Response:
    """«Terminar evento»: borra las frases, cambia el PIN y despide a los móviles."""
    _check_origin(request)
    app = request.app
    op: Session | None = app["live"].op
    if op is not None and not op.ws.closed:
        raise web.HTTPConflict(text="La transmisión sigue en marcha: pulsa «Parar» antes de terminar el evento")
    if op is not None:                            # la página se fue sin parar: ya no se la espera
        await op.finish()
        await op.leave()
    await app["room"].end_event()
    log.info("Evento terminado: frases borradas y PIN nuevo")
    return web.json_response({"ok": True, "pin": app["room"].pin})


# ---------------------------------------------------------------------------
# Estado del servidor (solo desde este ordenador)
# ---------------------------------------------------------------------------
async def healthz(request: web.Request) -> web.Response:
    app = request.app
    op: Session | None = app["live"].op
    report = app["health"].report(transcriber=app["transcriber"], room=app["room"],
                                  active=op is not None and not op.closed.is_set())
    stats = app["room"].stats()
    _check_origin(request)
    return _cors(request, web.json_response({
        **report, **app["health"].numbers(transcriber=app["transcriber"], room=app["room"]),
        "live": op is not None, "listeners": stats["listeners"],
        "bridge_ok": app["bridge"].ok if app["bridge"] else None,
        # Lo que la página necesita saber antes de empezar
        "src": app["room"].src, "engine": app["args"].engine, "model": app["args"].model,
        "translate": stats["translate"],
    }, headers={"Cache-Control": "no-store"}))


async def api_check(request: web.Request) -> web.Response:
    """Comprobación previa al culto: lo que se puede saber desde el servidor."""
    _check_origin(request)
    app = request.app
    health: Health = app["health"]
    await health.check_machine(app["data_dir"])
    tr = app["transcriber"]
    checks = []

    def add(name: str, ok: bool | None, text: str) -> None:
        checks.append({"id": name, "level": "ok" if ok else "warn" if ok is None else "alert", "text": text})
    if tr.state == "ready":
        add("whisper", True, "Whisper está listo")
    elif tr.state == "loading":
        add("whisper", None, "Whisper todavía se está cargando: espera un momento y repite")
    else:
        add("whisper", False, f"Whisper no arranca: {tr.error}")
    if app["translator"] and app["translator"].state != "ready":
        loading = app["translator"].state == "loading"
        add("translation", None if loading else False, "El traductor todavía se está cargando: espera un momento y repite"
            if loading else f"El traductor no arranca: {app['translator'].error}")
    elif app["translator"]:
        try:
            out, took = await app["translator"].translate("Gott ist treu.", "de", ["es"] if app["room"].src != "es"
                                                          else ["en"], timeout=15)
            add("translation", bool(out) or False, f"La traducción funciona ({took:.1f} s)" if out
                else "La traducción no devolvió nada")
        except Exception as exc:  # noqa: BLE001
            add("translation", False, f"La traducción falla: {str(exc)[:100] or 'no contesta'}")
    else:
        add("translation", None, "Sin traducción en el servidor: ejecuta  npm run setup:nllb")
    base, reachable = public_url(app)
    if app["bridge"]:
        add("room", app["bridge"].ok, "Los móviles pueden entrar por tu hosting" if app["bridge"].ok
            else "El hosting no responde: revisa internet y la clave del puente")
    else:
        add("room", True if reachable else None, f"Los móviles pueden entrar en {base}/oyente" if reachable
            else "Los móviles no pueden entrar (para eso: npm run start:sala)")
    if health.memory_gb is not None:
        add("memory", health.memory_gb >= 2 or (None if health.memory_gb >= 1 else False),
            f"Memoria libre: {health.memory_gb:.1f} GB")
    if health.disk_gb is not None:
        add("disk", health.disk_gb >= 5 or (None if health.disk_gb >= 1 else False),
            f"Disco libre: {health.disk_gb:.0f} GB")
    if health.thermal:
        add("thermal", None, health.thermal)
    return _cors(request, web.json_response({"checks": checks}, headers={"Cache-Control": "no-store"}))


async def oyente(request: web.Request) -> web.StreamResponse:
    return await page_response(request, request.app["web_dir"] / "oyente.html")


async def sala(request: web.Request) -> web.StreamResponse:
    return await page_response(request, request.app["web_dir"] / "sala.html")


@web.middleware
async def local_only(request: web.Request, handler):
    """Los móviles solo pueden abrir su página y su conexión; lo demás, solo este ordenador."""
    app = request.app
    if not host_allowed(request.host, app["hosts"]):
        # Una web ajena que hace pasar su nombre por este ordenador (ver net.host_allowed)
        log.warning("Petición rechazada: la dirección «%s» no es de este servidor (--allow-host)",
                    str(request.host)[:80])
        raise web.HTTPForbidden(text="Dirección no permitida")
    if not is_public_path(request.path):
        # Detrás de un túnel o proxy todo parece venir de este ordenador: entonces NO es local
        forwarded = any(h in request.headers for h in FORWARD_HEADERS)
        through_tunnel = host_name(request.host) in app["public_hosts"]
        if forwarded or through_tunnel or not is_local(request.remote):
            raise web.HTTPForbidden(text="Solo desde el ordenador del operador")
        # Otra web abierta en este navegador tampoco puede pedir datos «a ciegas»
        if (request.headers.get("Sec-Fetch-Site") == "cross-site"
                and request.headers.get("Sec-Fetch-Mode") != "navigate"
                and request.headers.get("Origin") not in app["args"].allow_origin):
            raise web.HTTPForbidden(text="Origen no permitido")
    return await handler(request)


# ---------------------------------------------------------------------------
# API de la herramienta de corrección y del modo idea
# ---------------------------------------------------------------------------
def _check_origin(request: web.Request) -> None:
    if not origin_allowed(request.headers.get("Origin"), request.app["args"].allow_origin):
        raise web.HTTPForbidden(text="Origen no permitido")


def _api_errors(fn):
    async def wrapper(request: web.Request):
        try:
            return await fn(request)
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        except FileNotFoundError:
            raise web.HTTPNotFound(text="No existe")
    return wrapper


@_api_errors
async def api_sessions(request: web.Request) -> web.Response:
    _check_origin(request)
    return web.json_response(await asyncio.to_thread(store.list_sessions, request.app["data_dir"]))


@_api_errors
async def api_session(request: web.Request) -> web.Response:
    _check_origin(request)
    return web.json_response(await asyncio.to_thread(
        store.get_session, request.app["data_dir"], request.match_info["sid"]))


@_api_errors
async def api_update_segment(request: web.Request) -> web.Response:
    _check_origin(request)
    body = await request.json()
    rec = await asyncio.to_thread(store.update_segment, request.app["data_dir"], request.match_info["sid"],
                                  request.match_info["seg"], body.get("text"), body.get("status", ""))
    return web.json_response(rec)


@_api_errors
async def api_session_meta(request: web.Request) -> web.Response:
    _check_origin(request)
    body = await request.json()
    meta = await asyncio.to_thread(store.set_session_meta, request.app["data_dir"], request.match_info["sid"],
                                   body.get("purpose"), body.get("note"))
    return web.json_response(meta)


@_api_errors
async def api_delete_session(request: web.Request) -> web.Response:
    """Borra una sesión guardada (audio y texto). La página pide confirmación antes."""
    _check_origin(request)
    sid = request.match_info["sid"]
    op: Session | None = request.app["live"].op
    if op is not None and op.recorder is not None and op.recorder.dir is not None and op.recorder.dir.name == sid:
        raise ValueError("Esta sesión se está grabando ahora: para la transmisión antes de borrarla")
    n = await asyncio.to_thread(store.delete_session, request.app["data_dir"], sid)
    log.info("Sesión %s borrada (%d frases)", sid, n)
    return web.json_response({"ok": True, "segments": n})


@_api_errors
async def api_audio(request: web.Request) -> web.StreamResponse:
    sid, seg = request.match_info["sid"], request.match_info["seg"]
    if not store.SESSION_RE.match(sid) or not store.SEGMENT_RE.match(seg):
        raise ValueError("ruta no válida")
    path = request.app["data_dir"] / sid / f"{seg}.wav"
    if not path.exists():
        raise FileNotFoundError(seg)
    return web.FileResponse(path, headers={"Cache-Control": "no-store"})


def _cors(request: web.Request, resp: web.StreamResponse) -> web.StreamResponse:
    """Permite usar el modo idea desde la página abierta en otro puerto local."""
    origin = request.headers.get("Origin")
    if origin and origin_allowed(origin, request.app["args"].allow_origin):
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Vary"] = "Origin"
        resp.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
    return resp


async def api_idea_status(request: web.Request) -> web.Response:
    _check_origin(request)
    return _cors(request, web.json_response(await request.app["idea"].status()))


async def api_idea(request: web.Request) -> web.Response:
    _check_origin(request)
    try:
        # La página lo envía como text/plain para evitar la consulta previa CORS
        body = json.loads(await request.text())
        latest = str(body.get("text", ""))[:2000]
        context = [str(c)[:1000] for c in body.get("context", [])][-4:]
        src, tgt = str(body.get("src", "de"))[:5], str(body.get("tgt", "es"))[:5]
        literal = str(body.get("literal", ""))[:2000]
        context_literal = [str(c)[:1000] for c in body.get("context_literal", [])][-4:]
    except (ValueError, AttributeError, TypeError):
        raise web.HTTPBadRequest(text="Petición no válida")
    if not latest.strip():
        return _cors(request, web.json_response({"idea": "", "ms": 0}))
    metrics: Metrics = request.app["metrics"]
    idea: IdeaClient = request.app["idea"]
    # Protección: la transcripción es lo esencial. Si Whisper va lento, hay frases esperando
    # traducción u Ollama está fallando, las ideas esperan.
    if (metrics.whisper_overloaded(request.app["args"].idea_pause) or request.app["room"].pending > BUSY_PENDING
            or time.monotonic() < idea.paused_until):
        metrics.log("idea", ms=0, result="paused", whisper_cost=round(metrics.whisper_cost, 2))
        return _cors(request, web.json_response({"paused": True, "whisper_cost": round(metrics.whisper_cost, 1)}))
    try:
        result = await idea.idea(context, latest, src, tgt, literal, context_literal)
        idea.failures = 0
    except Exception as exc:  # noqa: BLE001
        idea.failures += 1
        if idea.failures >= 3:                   # Ollama caído: no insistir en cada frase
            idea.failures, idea.paused_until = 0, time.monotonic() + 60
        log.warning("Modo idea: %s", exc)
        metrics.log("idea", ms=0, result="error", error=str(exc)[:120])
        return _cors(request, web.json_response({"error": str(exc)[:200]}, status=503))
    outcome = ("busy" if result.get("busy") else "error" if result.get("error")
               else "ok" if result.get("idea") else "empty")
    metrics.log("idea", ms=result.get("ms", 0), result=outcome)
    return _cors(request, web.json_response(result))


async def corregir(request: web.Request) -> web.StreamResponse:
    return await page_response(request, request.app["web_dir"] / "corregir.html")


async def index(request: web.Request) -> web.StreamResponse:
    page = request.app["web_dir"] / "index.html"
    if page.exists():
        return await page_response(request, page)
    return web.Response(text="Servidor Whisper activo. Abre la página web del apuntador.")


# ---------------------------------------------------------------------------
# Arranque
# ---------------------------------------------------------------------------
def pin_arg(value: str) -> str:
    if not re.fullmatch(r"[0-9]{4,8}", value):
        raise argparse.ArgumentTypeError("el PIN tiene que tener de 4 a 8 cifras")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Servidor local: Whisper + traducción NLLB")
    parser.add_argument("--engine", choices=("torch", "mlx", "mock"), default="torch",
                        help="Motor: torch (por defecto), mlx (Apple, opcional) o mock (simulado, para pruebas)")
    parser.add_argument("--audio-ctx", choices=("full", "auto"), default="full",
                        help="Solo MLX. auto = procesar solo la duración real de cada frase (experimental)")
    parser.add_argument("--model", default=DEFAULT_MODEL,
                        help="Modelo (por defecto: Whisper turbo ajustado a suizo alemán). "
                             "«turbo» = Whisper turbo general (para prédicas en otros idiomas)")
    parser.add_argument("--language", default="de",
                        help="Idioma de la prédica (de = alemán/suizo alemán; con otro idioma usa --model turbo)")
    parser.add_argument("--device", default=None, help="mps | cuda | cpu (por defecto, el mejor disponible)")
    parser.add_argument("--host", default="127.0.0.1",
                        help="127.0.0.1 = solo este ordenador. 0.0.0.0 = también los móviles de la misma "
                             "red (sala con QR; npm run start:sala)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--partial-every", type=float, default=0.0,
                        help="Segundos entre textos provisionales. Por defecto 0 = desactivado: solo frases "
                             "definitivas. Medido en un MacBook Air M3: con provisionales, 1 min de voz pedía "
                             "~78 s de cálculo y se quedaba atrás; sin ellos, ~30 s. Activar en Mac potentes: 1.0")
    parser.add_argument("--silence", type=float, default=0.5, help="Pausa (s) que cierra una frase")
    parser.add_argument("--min-seg", type=float, default=0.0,
                        help="No cortar en una pausa antes de estos segundos, salvo que dure 2 s: trozos más enteros")
    parser.add_argument("--max-seg", type=float, default=6.0,
                        help="Duración máxima (s) de un segmento si el predicador no hace pausas")
    parser.add_argument("--gate-db", type=float, default=-50.0,
                        help="Puerta de volumen (dBFS): frases más flojas no se mandan al modelo. "
                             "-50 solo quita casi-silencio; usa -200 para desactivarla")
    parser.add_argument("--beam", type=int, default=1,
                        help="Búsqueda amplia en frases definitivas (1 = la más rápida). Medir con evaluate.py")
    parser.add_argument("--context", choices=("none", "confirmed"), default="none",
                        help="confirmed = dar a Whisper el final de la frase anterior como contexto. "
                             "Medir con evaluate.py antes de usarlo")
    parser.add_argument("--vocab", nargs="?", const=str(HERE / "vocab" / "de.txt"),
                        default="", metavar="ARCHIVO",
                        help="Vocabulario bíblico para Whisper. APAGADO por defecto: una lista con comas puede "
                             "hacer que Whisper invente listas de palabras. Medir con evaluate.py --vocab")
    parser.add_argument("--translate", choices=("auto", "ct2", "transformers", "off", "fake"), default="auto",
                        help="Traducción NLLB en el servidor. auto = si está instalada (bash tools/setup_nllb.sh)")
    parser.add_argument("--despierto", action="store_true",
                        help="El Mac no se duerme mientras alguien transmita o escuche (arranque automático)")
    parser.add_argument("--traducir-con", choices=("mac", "azure"), default="mac",
                        help="azure = traductor de Microsoft: envía el TEXTO de la prédica (no el audio); "
                             "si falla, traduce el Mac")
    parser.add_argument("--traductor-region", default="switzerlandwest", help="Región del recurso Traductor de Azure")
    parser.add_argument("--mt-beams", type=int, default=1,
                        help="Búsqueda de la traducción. 1 = medido en un M3: 14 idiomas en 1,9 s por frase "
                             "(con 2: 3,1 s)")
    parser.add_argument("--mt-threads", type=int, default=4, help="Núcleos del procesador para traducir")
    parser.add_argument("--mt-device", choices=("cpu", "mps"), default="cpu",
                        help="Dónde traduce NLLB: cpu (deja la tarjeta gráfica a Whisper) o mps "
                             "(tarjeta gráfica, experimental; compite con Whisper). Elegir con bench_mt.py --comparar")
    parser.add_argument("--llm-langs", default="", metavar="IDIOMAS",
                        help="Idiomas que traduce Ollama (TranslateGemma) en vez de NLLB, p. ej. es,en. "
                             "Vacío = solo NLLB. Medir antes con  npm run bench:ollama")
    parser.add_argument("--llm-model", default="translategemma",
                        help="Modelo de Ollama para traducir (por defecto translategemma, 4B)")
    parser.add_argument("--llm-timeout", type=float, default=4.0, metavar="SEG",
                        help="Si Ollama tarda más, esa frase la traduce NLLB")
    parser.add_argument("--data-dir", default=str(HERE / "training-data"),
                        help="Carpeta donde se guardan las frases para entrenamiento")
    parser.add_argument("--idea-model", default="gemma3:4b",
                        help="Modelo de Ollama SIN razonamiento para el modo idea (por defecto gemma3:4b)")
    parser.add_argument("--idea-input", choices=("ambos", "literal"), default="literal",
                        help="Qué recibe el modelo: solo la traducción literal (por defecto) u original + literal")
    parser.add_argument("--idea-pause", type=float, default=2.0, metavar="SEG",
                        help="Pausar el modo idea mientras Whisper tarde más de SEG por paso")
    parser.add_argument("--no-metrics", action="store_true", help="No guardar el registro de rendimiento")
    parser.add_argument("--pin", default=None, type=pin_arg,
                        help="PIN de la sala, de 4 a 8 cifras (por defecto, uno al azar: 4 cifras en la Wi-Fi, "
                             "6 si se entra por internet)")
    parser.add_argument("--no-recordar-sala", action="store_true",
                        help="No guardar el PIN ni las últimas frases para poder seguir tras un reinicio "
                             "(por defecto se guardan en .sala-actual.json hasta «Terminar evento»; caducan a las 6 h)")
    parser.add_argument("--allow-host", action="append", default=[], metavar="NOMBRE",
                        help="Otro nombre con el que se llega a este servidor (p. ej. detrás de un proxy). Repetible.")
    parser.add_argument("--whisper-timeout", type=float, default=15.0, metavar="SEG",
                        help="Si Whisper tarda más en una frase, se reinicia solo y la repite")
    parser.add_argument("--whisper-en-hilo", action="store_true",
                        help="Whisper dentro del servidor, como antes: si se cuelga no se puede reiniciar solo")
    parser.add_argument("--unir-frases", type=float, default=0.0, metavar="SEG",
                        help="Esperar hasta SEG segundos por si la frase continúa y traducirla entera: mejor "
                             "traducción, algo más tarde. 0 = apagado (la sala para móviles arranca con 5)")
    parser.add_argument("--voz", choices=("off", "azure"), default="off",
                        help="azure = voces naturales para los oyentes: envía a Microsoft el TEXTO traducido (no el audio)")
    parser.add_argument("--voz-region", default="switzerlandnorth", help="Región del recurso de Voz de Azure")
    parser.add_argument("--voz-limite", type=int, default=cloud_voice.MONTH_LIMIT, metavar="CARACTERES",
                        help="Caracteres al mes que se pueden gastar en Azure; después, la voz del móvil")
    parser.add_argument("--caducidad-dias", type=int, default=0, metavar="DÍAS",
                        help="Al arrancar, BORRAR las frases guardadas para entrenamiento de hace más de DÍAS. "
                             "0 = no borrar nunca (por defecto)")
    parser.add_argument("--public-url", default="",
                        help="Dirección pública para el QR (p. ej. un túnel). Por defecto, la IP de este Mac")
    parser.add_argument("--puente", default="", metavar="URL",
                        help="Puente en tu hosting: dirección de api.php (p. ej. https://tu-web.ch/traductor/api.php). "
                             "Los móviles entran por el hosting; la clave va en .clave-puente")
    parser.add_argument("--puente-clave", default="", help="Clave del puente (mejor en el archivo .clave-puente)")
    parser.add_argument("--max-listeners", type=int, default=300, help="Máximo de móviles en la sala")
    parser.add_argument("--allow-origin", action="append", default=[],
                        help="Permitir otra web (p. ej. https://usuario.github.io). Repetible. "
                             "«null» = la página abierta con doble clic (menos seguro)")
    parser.add_argument("--verbose", action="store_true")
    return parser


def build_app(args: argparse.Namespace, transcriber=None, translator: TranslationService | None = None,
              metrics_dir: Path | None = None) -> web.Application:
    """Crea la aplicación. Las pruebas pasan su propio motor y traductor (sin modelos)."""
    app = web.Application(middlewares=[local_only])
    app.on_response_prepare.append(add_security_headers)
    app["args"] = args
    public_host = host_name(args.public_url.split("://", 1)[-1].split("/", 1)[0]) if args.public_url else ""
    app["public_hosts"] = {public_host} - {""}
    app["hosts"] = {h.lower() for h in args.allow_host} | app["public_hosts"] | {args.host.lower()}
    app["live"] = SimpleNamespace(op=None, grace=RESUME_GRACE)        # «op»: la página que transmite (Session)
    app["closing"] = asyncio.Event()             # el servidor se está cerrando
    app["sockets"] = weakref.WeakSet()
    tasks: set[asyncio.Task] = set()

    def spawn(coro) -> asyncio.Task:
        """Tarea suelta que no se pierde ni falla en silencio."""
        task = asyncio.create_task(coro)
        tasks.add(task)

        def done(t: asyncio.Task) -> None:
            tasks.discard(t)
            if not t.cancelled() and t.exception():
                log.error("Fallo en una tarea de fondo", exc_info=t.exception())
        task.add_done_callback(done)
        return task
    app["spawn"] = spawn
    app["web_dir"] = HERE.parent / "web"
    app["apk"] = HERE.parent / "android" / "traductor.apk"
    if transcriber is None:
        vocab = ""
        if args.vocab:
            vp = Path(args.vocab)
            if vp.exists():
                vocab = " ".join(vp.read_text(encoding="utf-8").split())
            else:
                log.warning("No existe el vocabulario %s: se sigue sin él", vp)
        options = (args.engine, args.model, args.device, args.language, vocab,
                   args.audio_ctx, args.beam, args.context)
        if args.engine == "mock" or args.whisper_en_hilo:
            transcriber = make_transcriber(*options)
        else:
            from asr_process import ProcessTranscriber
            transcriber = ProcessTranscriber(*options, timeout=args.whisper_timeout,
                                             beams=args.beam, context=args.context)
    app["transcriber"] = transcriber
    if translator is None:
        backend = lazy_backend(args.translate, beams=args.mt_beams, threads=args.mt_threads,
                               device=args.mt_device)
        if getattr(args, "llm_langs", "") and args.translate not in ("off", "fake"):
            backend = load_hybrid(backend, args.llm_langs, args.llm_model, args.llm_timeout)
        backend = cloud_translate.build(args, backend, Path(args.data_dir).resolve().parent)
        translator = TranslationService(backend) if backend else None
    app["translator"] = translator
    # Secreto para firmar los pases de los móviles: junto a la carpeta de datos, fuera de git
    private = Path(args.data_dir).resolve().parent
    secret = load_secret(private / ".secret-sala")
    remembered = RoomStateFile(private / ".sala-actual.json")
    if args.no_recordar_sala:
        remembered.delete()
    # Por internet lo puede intentar cualquiera: PIN más largo que en la Wi-Fi de la sala
    by_internet = bool(args.puente or args.public_url)
    app["room"] = Room(args.language, pin=args.pin, secret=secret, translator=translator,
                       pin_digits=6 if by_internet else 4,
                       state=None if args.no_recordar_sala else remembered)
    app["bridge"] = None
    if getattr(args, "puente", ""):
        from bridge import Bridge, load_key
        if not args.puente.startswith("https://") and not args.puente.startswith("http://127.0.0.1"):
            raise SystemExit("--puente debe empezar por https:// (el PIN y las frases van por internet)")
        app["bridge"] = Bridge(args.puente.rstrip("/"), load_key(args.puente_clave), app["room"])
        app["room"].bridge = app["bridge"]
    app["dialect"] = Dialect.load()
    if len(app["dialect"]):
        log.info("Dialecto: %d palabras revisadas → alemán estándar", len(app["dialect"]))
    app["data_dir"] = Path(args.data_dir)
    app["idea"] = IdeaClient(args.idea_model, input_mode=args.idea_input)
    app["health"] = Health(wait=args.unir_frases * PATIENCE, longer=args.max_seg - 6.0)
    app["metrics"] = Metrics(metrics_dir or HERE / "metrics", enabled=not args.no_metrics)
    app["metrics"].log("start", model=args.model, engine=args.engine, audio_ctx=args.audio_ctx,
                       idea_model=args.idea_model, idea_input=args.idea_input, max_seg=args.max_seg,
                       partial_every=args.partial_every, vocab=bool(args.vocab), beam=args.beam,
                       context=args.context, gate_db=args.gate_db, unir=args.unir_frases, min_seg=args.min_seg,
                       translate=translator.name if translator else "off")

    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/ws/oyente", ws_listener)
    app.router.add_get("/oyente", oyente)
    app.router.add_get("/traductor.apk", android_app)
    app.router.add_get("/sala", sala)
    app.router.add_get("/voz/{id}", voice_audio)
    app.router.add_get("/healthz", healthz)
    app.router.add_get("/api/comprobar", api_check)
    app.router.add_get("/api/room", api_room)
    app.router.add_post("/api/room/end", api_room_end)
    app.router.add_get("/api/qr.svg", api_qr)
    app.router.add_get("/corregir", corregir)
    app.router.add_get("/api/idea/status", api_idea_status)
    app.router.add_post("/api/idea", api_idea)
    app.router.add_get("/api/sessions", api_sessions)
    app.router.add_get("/api/sessions/{sid}", api_session)
    app.router.add_post("/api/sessions/{sid}", api_session_meta)
    app.router.add_post("/api/sessions/{sid}/delete", api_delete_session)
    app.router.add_post("/api/sessions/{sid}/segments/{seg}", api_update_segment)
    app.router.add_get("/api/audio/{sid}/{seg}", api_audio)
    if app["web_dir"].is_dir():
        app.router.add_static("/static", app["web_dir"], show_index=False)
    if (app["web_dir"] / "glossary").is_dir():
        app.router.add_static("/glossary", app["web_dir"] / "glossary", show_index=False)
    if (app["web_dir"] / "js").is_dir():
        app.router.add_static("/js", app["web_dir"] / "js", show_index=False)

    metrics, health, room = app["metrics"], app["health"], app["room"]
    room.set_cloud(cloud_voice.build(args, private))

    def on_latency(secs: float, n: int) -> None:
        metrics.log("latency", ms=round(secs * 1000), langs=n)
        health.translated(secs)

    def on_total(secs: float) -> None:
        metrics.log("total", ms=round(secs * 1000))
        health.delivered(secs)
    room.on_latency, room.on_total, room.on_error = on_latency, on_total, health.error

    awake = Awake()

    async def _pulse() -> None:
        """Latido cada 5 s: semáforo para el operador y señal de vida para los móviles."""
        last, n = None, 0
        while True:
            if n % 6 == 0:
                await health.check_machine(app["data_dir"])
            msg = health_message(app)
            if app["live"].op is not None:
                await app["live"].op.tell(msg)
            if n % 2 == 0:
                room.beat()
            if args.despierto:
                awake.keep(app["live"].op is not None or bool(room.listeners))
            summary = (msg["level"], tuple(i["id"] for i in msg["items"]))
            if summary != last:
                metrics.log("health", level=msg["level"], items=list(summary[1]))
                last = summary
            n += 1
            await asyncio.sleep(5)

    async def _load() -> None:
        try:
            await app["transcriber"].ready()
            if app["transcriber"].can_restart:
                log.info("Whisper listo")
        except Exception:  # noqa: BLE001  (ya está anotado; la página lo muestra)
            pass

    async def _load_translator() -> None:
        if app["translator"] and await app["translator"].load():
            log.info("Traductor listo")
            room.translator_ready()

    async def _start_room(app_: web.Application) -> None:
        for sid in store.expired_sessions(app_["data_dir"], args.caducidad_dias):
            n = await asyncio.to_thread(store.delete_session, app_["data_dir"], sid)
            log.info("Sesión %s borrada por antigua (%d frases, --caducidad-dias %d)", sid, n, args.caducidad_dias)
        room.start()
        if app_["bridge"]:
            app_["bridge"].start()
        spawn(supervise("latido", _pulse, lambda name, _exc: health.error(name)))
        spawn(_load())
        spawn(_load_translator())
        if room.cloud:
            spawn(room.cloud.load_voices())

    async def _shutdown(app_: web.Application) -> None:
        """Al parar el servidor: cerrar las conexiones ya, sin esperar a que cada móvil conteste."""
        app_["closing"].set()
        closing = [asyncio.create_task(ws.close(code=WSCloseCode.GOING_AWAY, message=b"El servidor se cierra",
                                                drain=False)) for ws in set(app_["sockets"])]
        if closing:
            await asyncio.wait(closing, timeout=2)       # un móvil dormido no contesta: no se le espera

    async def _close(app_: web.Application) -> None:
        for task in list(tasks):
            task.cancel()
        await room.stop()
        if app_["bridge"]:
            await app_["bridge"].stop()
        await app_["idea"].close()
        if room.cloud:
            await room.cloud.close()
        awake.keep(False)
        await asyncio.to_thread(app_["transcriber"].close)
    app.on_startup.append(_start_room)
    app.on_shutdown.append(_shutdown)
    app.on_cleanup.append(_close)
    return app


class Awake:
    """Con --despierto: `caffeinate` solo mientras hace falta; si el servidor muere, termina con él (-w)."""

    def __init__(self, command: tuple = ("/usr/bin/caffeinate", "-dims", "-w", str(os.getpid()))):
        self.command, self.process = command, None

    def keep(self, on: bool) -> None:
        running = self.process is not None and self.process.poll() is None
        if on and not running:
            try:
                self.process = subprocess.Popen(self.command)
            except OSError as exc:
                log.warning("No se puede evitar que el Mac se duerma: %s", exc)
        elif not on and running:
            self.process.terminate()
            self.process.wait()
            self.process = None


def app_port_busy(host: str, port: int) -> bool:
    """Se mira ANTES de cargar los modelos: así el aviso sale al momento y no un minuto después."""
    import socket
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError:
            return True
    return False


def main() -> None:
    args = build_parser().parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    # Silenciar mensajes técnicos que no son errores (descargas, avisos de transformers)
    for noisy in ("httpx", "huggingface_hub", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if app_port_busy(args.host, args.port):
        raise SystemExit(f"El puerto {args.port} ya está ocupado: ¿hay otro servidor abierto en otra ventana?")
    app = build_app(args)
    if app["translator"]:
        log.info("Traducción en el servidor activa (%s)", app["translator"].name)
    log.info("Abre http://localhost:%d en Chrome%s", args.port,
             "" if app["transcriber"].state == "ready" else " (los modelos se terminan de cargar mientras tanto)")
    base, reachable = public_url(app)
    if app["bridge"]:
        log.info("Sala para móviles por el hosting: %s · PIN %s · QR en http://localhost:%d/sala",
                 app["bridge"].base, app["room"].pin, args.port)
    elif reachable:
        log.info("Sala para móviles: %s/oyente · PIN %s · QR en http://localhost:%d/sala",
                 base, app["room"].pin, args.port)
    else:
        log.info("Sala para móviles desactivada (solo este ordenador). Para activarla: npm run start:sala")
    web.run_app(app, host=args.host, port=args.port, print=None, shutdown_timeout=5)
    # Un hilo atascado (Whisper o el traductor) impediría cerrar el programa: aquí ya está todo guardado
    logging.shutdown()
    os._exit(0)


if __name__ == "__main__":
    main()
