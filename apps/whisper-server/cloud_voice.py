"""
Voces naturales de Azure Speech para los oyentes (opcional: --voz azure).

  - Solo sale del Mac el TEXTO traducido, y solo si alguien tiene «Escuchar» con una voz de Azure.
  - Cada frase se pide una vez por idioma y voz, y ese audio sirve a todos los móviles que la usan.
  - Límites del plan gratuito: caracteres al mes (contador propio, en .voz-gasto.json) y peticiones por minuto.
  - Si falla, tarda o se acaba lo gratuito, el móvil lee esa frase con su propia voz.
La clave está en el Llavero del Mac (azure-speech-key) o en AZURE_SPEECH_KEY; nunca en el proyecto.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import subprocess
import time
from collections import OrderedDict, deque
from pathlib import Path
from typing import Awaitable, Callable
from xml.sax.saxutils import escape

from net import tls_context

log = logging.getLogger("whisper-server")

# La primera de cada idioma es la que sale elegida. Al arrancar se pide a Azure la lista completa (load_voices);
# estas son las que se ofrecen si no contesta.
VOICES: dict[str, list[tuple[str, str]]] = {
    "es": [("es-ES-ElviraNeural", "Elvira · España"), ("es-ES-AlvaroNeural", "Álvaro · España"),
           ("es-ES-XimenaMultilingualNeural", "Ximena · España"), ("es-ES-IsidoraMultilingualNeural", "Isidora · España"),
           ("es-ES-TristanMultilingualNeural", "Tristán · España"),
           ("es-MX-DaliaMultilingualNeural", "Dalia · México"), ("es-MX-JorgeMultilingualNeural", "Jorge · México"),
           ("es-CO-SalomeNeural", "Salomé · Colombia"), ("es-CO-GonzaloNeural", "Gonzalo · Colombia")],
    "en": [("en-US-JennyNeural", "Jenny"), ("en-US-GuyNeural", "Guy")],
    "zh": [("zh-CN-XiaoxiaoNeural", "晓晓"), ("zh-CN-YunxiNeural", "云希")],
    "hi": [("hi-IN-SwaraNeural", "स्वरा"), ("hi-IN-MadhurNeural", "मधुर")],
    "ar": [("ar-SA-ZariyahNeural", "زارية"), ("ar-SA-HamedNeural", "حامد")],
    "fr": [("fr-FR-DeniseNeural", "Denise"), ("fr-FR-HenriNeural", "Henri")],
    "bn": [("bn-BD-NabanitaNeural", "নবনীতা"), ("bn-BD-PradeepNeural", "প্রদ্বীপ")],
    "pt": [("pt-BR-FranciscaNeural", "Francisca"), ("pt-BR-AntonioNeural", "Antônio")],
    "id": [("id-ID-GadisNeural", "Gadis"), ("id-ID-ArdiNeural", "Ardi")],
    "ur": [("ur-PK-UzmaNeural", "عظمیٰ"), ("ur-PK-AsadNeural", "اسد")],
    "ru": [("ru-RU-SvetlanaNeural", "Светлана"), ("ru-RU-DmitryNeural", "Дмитрий")],
    "de": [("de-DE-KatjaNeural", "Katja"), ("de-DE-ConradNeural", "Conrad")],
    "ja": [("ja-JP-NanamiNeural", "七海"), ("ja-JP-KeitaNeural", "圭太")],
    "mr": [("mr-IN-AarohiNeural", "आरोही"), ("mr-IN-ManoharNeural", "मनोहर")],
    "vi": [("vi-VN-HoaiMyNeural", "Hoài My"), ("vi-VN-NamMinhNeural", "Nam Minh")],
    "it": [("it-IT-ElsaNeural", "Elsa"), ("it-IT-DiegoNeural", "Diego")],
    "tr": [("tr-TR-EmelNeural", "Emel"), ("tr-TR-AhmetNeural", "Ahmet")],
    "uk": [("uk-UA-PolinaNeural", "Поліна"), ("uk-UA-OstapNeural", "Остап")],
    "fa": [("fa-IR-DilaraNeural", "دلارا"), ("fa-IR-FaridNeural", "فرید")],
    "pl": [("pl-PL-ZofiaNeural", "Zofia"), ("pl-PL-MarekNeural", "Marek")],
}
MONTH_LIMIT = 480_000      # el plan gratuito da 500.000: se deja un margen
PER_MINUTE = 19            # el plan gratuito admite 20 peticiones por minuto
MAX_ACTIVE = 3             # voces distintas a la vez, para no pasar de ahí
SLOT_WAIT = 4.0            # cuánto se espera hueco antes de dejar la frase a la voz del móvil
TIMEOUT = 6.0
KEEP = 200                 # audios en memoria (los últimos minutos)
BREAKER_FAILS, BREAKER_PAUSE = 3, 60.0
_WIDE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")

Post = Callable[[str, str], Awaitable[tuple[int, bytes]]]      # (voz, ssml) → (código, audio)


def cost(text: str) -> int:
    """Caracteres que cobra Azure: los chinos, japoneses y coreanos cuentan doble."""
    return len(text) + len(_WIDE.findall(text))


def catalog(raw: list[dict]) -> dict[str, list[tuple[str, str, str]]]:
    """
    Las voces de cada idioma de la app: primero la recomendada, luego las de su país y después las demás.
    Sin las HD (no está claro que entren en lo gratuito) ni el cantonés (la traducción es a mandarín).
    """
    out: dict[str, list[tuple[str, str, str]]] = {}
    for lang, main in VOICES.items():
        first = main[0][0]
        home = "-".join(first.split("-")[:2])
        mine = [v for v in raw if v["Locale"].split("-")[0] == lang and v["Locale"] != "zh-HK"
                and v.get("VoiceType") == "Neural" and ":" not in v["ShortName"] and v.get("Status") != "Deprecated"]
        mine.sort(key=lambda v: (v["ShortName"] != first, v["Locale"] != home, v["Locale"], v["LocalName"]))
        out[lang] = [(v["ShortName"], v["LocalName"], v["Locale"].split("-")[1]) for v in mine]
    return out


def load_key(service: str = "azure-speech-key", env: str = "AZURE_SPEECH_KEY") -> str:
    key = os.environ.get(env, "").strip()
    if key:
        return key
    try:
        out = subprocess.run(["security", "find-generic-password", "-a", "traductor", "-s", service, "-w"],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


class _Azure:
    def __init__(self, key: str, region: str):
        self.url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
        self.headers = {"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/ssml+xml",
                        "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3", "User-Agent": "traductor"}
        self._session = None

    async def __call__(self, voice: str, ssml: str) -> tuple[int, bytes]:
        import aiohttp
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT),
                                                  connector=aiohttp.TCPConnector(ssl=tls_context()))
        async with self._session.post(self.url, data=ssml.encode("utf-8"), headers=self.headers) as r:
            return r.status, await r.read()

    async def voices(self) -> list[dict]:
        import aiohttp
        url = self.url.rsplit("/", 1)[0] + "/voices/list"
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20),
                                         connector=aiohttp.TCPConnector(ssl=tls_context())) as s:
            async with s.get(url, headers={k: self.headers[k] for k in ("Ocp-Apim-Subscription-Key", "User-Agent")}) as r:
                r.raise_for_status()
                return await r.json(content_type=None)

    async def close(self) -> None:
        if self._session:
            await self._session.close()


class CloudVoice:
    def __init__(self, post: Post, usage_file: Path, limit: int = MONTH_LIMIT, clock=time.monotonic):
        self.post, self.usage_file, self.limit, self.clock = post, usage_file, limit, clock
        self.catalog: dict[str, list[tuple[str, str, str]]] = {}
        self.off = ""                                    # por qué no se usa (clave rechazada, cupo agotado)
        self.on_change: Callable[[], None] | None = None
        self.jobs: OrderedDict[tuple, str] = OrderedDict()       # (frase, idioma, voz) → "wait" | id | ""
        self.audio: OrderedDict[str, bytes] = OrderedDict()
        self._waiting: dict[tuple, list[Callable[[str], None]]] = {}
        self._tasks: set[asyncio.Task] = set()
        self._sent: deque[float] = deque()
        self._fails, self._paused_until = 0, -1e9
        self.month, self.used = self._read_usage()

    # --- gasto del mes ---
    @staticmethod
    def _this_month() -> str:
        return time.strftime("%Y-%m", time.gmtime())

    def _read_usage(self) -> tuple[str, int]:
        try:
            d = json.loads(self.usage_file.read_text(encoding="utf-8"))
            if d["month"] == self._this_month():
                return d["month"], int(d["chars"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return self._this_month(), 0

    def _spend(self, n: int) -> None:
        if self.month != self._this_month():
            self.month, self.used, self.off = self._this_month(), 0, ""
        self.used += n
        try:
            tmp = self.usage_file.with_name(self.usage_file.name + ".tmp")
            tmp.write_text(json.dumps({"month": self.month, "chars": self.used}), encoding="utf-8")
            tmp.replace(self.usage_file)
        except OSError as exc:
            log.warning("No se pudo anotar el gasto de voz: %s", exc)

    def stats(self) -> dict:
        return {"used": self.used, "limit": self.limit, "off": self.off}

    # --- voces ---
    def voices(self, lang: str) -> list[tuple[str, str, str]]:
        """Las que puede elegir el oyente: (id, nombre, región)."""
        if self.off:
            return []
        return self.catalog.get(lang) or [(v, name.split(" · ")[0], v.split("-")[1]) for v, name in VOICES.get(lang, [])]

    async def load_voices(self) -> None:
        """La lista completa de Azure (pedirla no gasta caracteres)."""
        try:
            self.catalog = catalog(await self.post.voices())
        except Exception as exc:  # noqa: BLE001
            log.warning("Voces de Azure: no llegó la lista completa (%s); se ofrecen las principales", type(exc).__name__)
            return
        log.info("Voces de Azure: %d para elegir", sum(map(len, self.catalog.values())))
        if self.on_change:
            self.on_change()

    def valid(self, lang: str, voice: str) -> bool:
        return any(v[0] == voice for v in self.voices(lang))

    def _turn_off(self, why: str) -> None:
        if not self.off:
            self.off = why
            log.warning("Voces de Azure apagadas (%s): los móviles usan su propia voz", why)
            if self.on_change:
                self.on_change()

    # --- una frase ---
    def request(self, seq: int, lang: str, voice: str, text: str, ready: Callable[[str], None],
                start: bool = True) -> str:
        """El id del audio si ya existe, "wait" si viene de camino (se avisará con `ready`) o "" si no habrá."""
        key = (seq, lang, voice)
        state = self.jobs.get(key)
        if state is None:
            if not start or self.off or self.clock() < self._paused_until:
                return ""
            if self.used + cost(text) > self.limit:
                self._turn_off("se acabó lo gratuito de este mes")
                return ""
            state = self.jobs[key] = "wait"
            while len(self.jobs) > KEEP:
                self.jobs.popitem(last=False)
            task = asyncio.create_task(self._make(key, text))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        if state == "wait":
            self._waiting.setdefault(key, []).append(ready)
        return state

    async def _slot(self) -> bool:
        end = self.clock() + SLOT_WAIT
        while True:
            now = self.clock()
            while self._sent and now - self._sent[0] >= 60:
                self._sent.popleft()
            if len(self._sent) < PER_MINUTE:
                self._sent.append(now)
                return True
            if now >= end:
                return False
            await asyncio.sleep(0.2)

    async def _make(self, key: tuple, text: str) -> None:
        _seq, _lang, voice = key
        audio_id = ""
        try:
            if await self._slot() and not self.off:
                locale = "-".join(voice.split("-")[:2])
                ssml = (f"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' "
                        f"xmlns:mstts='http://www.w3.org/2001/mstts' xml:lang='{locale}'>"
                        f"<voice name='{voice}'>"
                        # sin el silencio que Azure añade al principio y al final: las frases quedan seguidas
                        "<mstts:silence type='Leading-exact' value='0ms'/><mstts:silence type='Tailing-exact' value='250ms'/>"
                        f"{escape(text)}</voice></speak>")
                status, data = await asyncio.wait_for(self.post(voice, ssml), TIMEOUT + 1)
                if status == 200 and data:
                    self._spend(cost(text))
                    self._fails = 0
                    audio_id = secrets.token_urlsafe(18)      # nadie lo adivina: hace de permiso para descargarlo
                    self.audio[audio_id] = data
                    while len(self.audio) > KEEP:
                        self.audio.popitem(last=False)
                elif status in (401, 403):
                    self._turn_off("Azure rechaza la clave o se agotó el cupo")
                else:
                    self._failed(f"respuesta {status}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001  (sin internet, sin respuesta…)
            self._failed(type(exc).__name__)
        finally:
            if key in self.jobs:
                self.jobs[key] = audio_id
            for ready in self._waiting.pop(key, []):
                ready(audio_id)

    def _failed(self, why: str) -> None:
        self._fails += 1
        log.warning("Voz de Azure: %s. Esa frase la lee el móvil", why)
        if self._fails >= BREAKER_FAILS:
            self._fails = 0
            self._paused_until = self.clock() + BREAKER_PAUSE

    def clear(self) -> None:
        """«Terminar evento»: ningún audio en memoria."""
        for t in list(self._tasks):
            t.cancel()
        self._waiting.clear()
        self.jobs.clear()
        self.audio.clear()

    async def close(self) -> None:
        self.clear()
        if hasattr(self.post, "close"):
            await self.post.close()


def active_voices(wanted: list[tuple[str, str]], most: int = MAX_ACTIVE) -> dict[tuple[str, str], str]:
    """
    Qué voz suena para cada (idioma, voz) pedida. Con más de `most` distintas se quedan las que más gente
    usa; los demás oyen otra voz activa de su idioma, o "" (la de su móvil) si no hay ninguna.
    """
    count: dict[tuple[str, str], int] = {}
    for w in wanted:
        count[w] = count.get(w, 0) + 1
    kept = sorted(count, key=lambda w: (-count[w], w))[:most]
    return {w: w[1] if w in kept else next((v for lang, v in kept if lang == w[0]), "") for w in count}


def build(args, data_dir: Path) -> CloudVoice | None:
    if args.voz != "azure":
        return None
    key = load_key()
    if not key:
        log.warning("Voces de Azure: falta la clave (Llavero: azure-speech-key). Los móviles usan su propia voz")
        return None
    return CloudVoice(_Azure(key, args.voz_region), data_dir / ".voz-gasto.json", args.voz_limite)
