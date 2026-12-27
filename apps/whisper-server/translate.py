"""
Traducción en el servidor con NLLB-200 (Meta), gratis y en este ordenador.

  - Un solo modelo traduce entre los 15 idiomas en cualquier dirección.
  - Corre en el procesador (CPU): la tarjeta gráfica queda libre para Whisper.
  - Motor rápido: CTranslate2 con el modelo convertido (bash tools/setup_nllb.sh).
    Si no está, se usa transformers (más lento) o se queda desactivado.
  - Licencia del modelo: CC BY-NC 4.0 → solo uso NO comercial (como el modelo suizo).

Opcional: un modelo de Ollama (TranslateGemma) traduce los 2-3 idiomas con más oyentes y NLLB
el resto. Si Ollama falla o tarda más de lo permitido, esa frase la traduce NLLB (--llm-langs).

Antes de traducir: glosario bíblico (si existe para la pareja) y frases fijas litúrgicas.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from sentences import split_sentences
from model_versions import load_with_cache, quiet_transformers, revision_for

log = logging.getLogger("whisper-server")

HERE = Path(__file__).resolve().parent
GLOSSARY_DIR = HERE.parent / "web" / "glossary"
FIXED_FILE = HERE / "vocab" / "frases-fijas.json"
CT2_DIR = HERE / "models" / "nllb-600m-ct2"
HF_MODEL = "facebook/nllb-200-distilled-600M"

# Los 15 idiomas más hablados (Ethnologue 2026), código corto → código NLLB.
LANGUAGES: dict[str, tuple[str, str]] = {
    "en": ("eng_Latn", "inglés"),
    "zh": ("zho_Hans", "chino (simplificado)"),
    "hi": ("hin_Deva", "hindi"),
    "es": ("spa_Latn", "español"),
    "ar": ("arb_Arab", "árabe"),
    "fr": ("fra_Latn", "francés"),
    "bn": ("ben_Beng", "bengalí"),
    "pt": ("por_Latn", "portugués"),
    "id": ("ind_Latn", "indonesio"),
    "ur": ("urd_Arab", "urdu"),
    "ru": ("rus_Cyrl", "ruso"),
    "de": ("deu_Latn", "alemán"),
    "ja": ("jpn_Jpan", "japonés"),
    "mr": ("mar_Deva", "maratí"),
    "vi": ("vie_Latn", "vietnamita"),
}
# Otros que NLLB también cubre (por si los oyentes reales los necesitan)
EXTRA_LANGUAGES: dict[str, tuple[str, str]] = {
    "it": ("ita_Latn", "italiano"),
    "tr": ("tur_Latn", "turco"),
    "uk": ("ukr_Cyrl", "ucraniano"),
    "fa": ("pes_Arab", "persa"),
    "ti": ("tir_Ethi", "tigriña"),
    "pl": ("pol_Latn", "polaco"),
}
ALL_LANGUAGES = {**LANGUAGES, **EXTRA_LANGUAGES}
MAX_TARGETS = 15


def short_code(code: str) -> str:
    """de-CH → de, pt-BR → pt."""
    return (code or "").split("-")[0].lower()


def clean_targets(targets, src: str) -> list[str]:
    """Idiomas pedidos que se pueden traducir (sin repetir, sin el de origen, como mucho 15)."""
    out: list[str] = []
    for t in targets or []:
        t = short_code(str(t))
        if t in ALL_LANGUAGES and t != short_code(src) and t not in out:
            out.append(t)
    return out[:MAX_TARGETS]


# ---------------------------------------------------------------------------
# Glosario y frases fijas
# ---------------------------------------------------------------------------
# Palabras del glosario bíblico que a veces no son el término: se dejan como están según lo que
# haya justo delante («Christmas Eve» no es Eva). La página usa la misma regla (js/glosario.js).
NOT_AFTER = {"eve": re.compile(r"(?:christmas|new year['’]?s)\s+$", re.IGNORECASE)}
MAX_USER_TERMS = 2000
PAIR_RE = re.compile(r"^[a-z]{2,3}>[a-z]{2,3}$")


def same_case(term: str, found: str) -> bool:
    """
    ¿Está escrito como el término? «Pont» (Ponto) no es «pont» (puente), ni «Ai» es «AI».
    Se admite TODO EN MAYÚSCULAS solo en palabras largas («JESAJA»).
    """
    a, b = "".join(term.split()), "".join(found.split())
    return a == b or (len(b) > 4 and b.isupper())


class Glossary:
    """
    Mismo comportamiento que la página: antes de traducir, los términos del idioma de origen
    se sustituyen por su forma fija en el idioma de destino (nombres bíblicos, «Abendmahl» → «Santa Cena»).

    Los términos propios que manda la página (set_user) mandan sobre el glosario incorporado y
    no distinguen mayúsculas; los del incorporado sí (ver same_case).
    """

    def __init__(self, directory: Path = GLOSSARY_DIR):
        self.directory = directory
        self.user: dict[str, dict[str, str]] = {}
        self.builtin = True
        self._cache: dict[str, tuple[re.Pattern | None, dict[str, tuple[str, str, bool]]]] = {}

    def set_user(self, glossary, builtin: bool = True) -> int:
        """Términos propios de la página: {"de>es": {"Pfarrei": "parroquia"}}. Devuelve cuántos valen."""
        clean: dict[str, dict[str, str]] = {}
        total = 0
        for pair, terms in (glossary.items() if isinstance(glossary, dict) else ()):
            if not isinstance(pair, str) or not PAIR_RE.match(pair) or not isinstance(terms, dict):
                continue
            for k, v in terms.items():
                if total >= MAX_USER_TERMS or not isinstance(v, str):
                    continue
                k, v = " ".join(k.split())[:80], " ".join(v.split())[:80]
                if k and v:
                    clean.setdefault(pair, {})[k] = v
                    total += 1
        if clean != self.user or bool(builtin) != self.builtin:
            self.user, self.builtin = clean, bool(builtin)
            self._cache = {}                      # se recalcula al usarlo (otro hilo puede estar leyendo)
        return total

    def _load(self, pair: str):
        if pair in self._cache:
            return self._cache[pair]
        a, b = pair.split(">")
        path = self.directory / f"{a}-{b}.json"
        entries: dict[str, str] = {}
        if self.builtin and path.exists():
            try:
                entries = json.loads(path.read_text(encoding="utf-8")).get("entries", {})
            except ValueError:
                log.warning("Glosario ilegible: %s", path)
        mine = self.user.get(pair, {})
        mine_norm = {k.lower() for k in mine}
        entries = {k: v for k, v in entries.items() if " ".join(k.lower().split()) not in mine_norm}
        entries.update(mine)
        norm = {" ".join(k.lower().split()): (k, v, k in mine) for k, v in entries.items()}
        keys = sorted(entries, key=len, reverse=True)
        pattern = None
        if keys:
            body = "|".join(re.escape(k).replace(r"\ ", r"\s+") for k in keys)
            pattern = re.compile(rf"(?<![\w])(?:{body})(?![\w])", re.IGNORECASE)
        loaded = (pattern, norm)
        self._cache[pair] = loaded
        return loaded

    def size(self, src: str, tgt: str) -> int:
        return len(self._load(f"{short_code(src)}>{short_code(tgt)}")[1])

    def apply(self, text: str, src: str, tgt: str) -> str:
        pattern, norm = self._load(f"{short_code(src)}>{short_code(tgt)}")
        if not pattern:
            return text

        def repl(m: re.Match) -> str:
            found = m.group(0)
            key = " ".join(found.lower().split())
            term, value, mine = norm.get(key, (found, found, True))
            if mine:
                return value
            before = NOT_AFTER.get(key)
            if not same_case(term, found) or (before and before.search(text[:m.start()])):
                return found
            return value
        return pattern.sub(repl, text)


class FixedPhrases:
    """
    Frases litúrgicas que no deben pasar por el traductor («Amen.», «Halleluja!»).
    Solo se usan si la frase ENTERA es una de ellas. En un idioma sin forma revisada se deja
    la palabra tal cual: medido el 24.11.2026, NLLB tradujo «Amen.» al chino como «estar
    dispuesto»; un «Amen» sin traducir se entiende, una traducción inventada no.
    """

    def __init__(self, path: Path = FIXED_FILE):
        self.phrases: dict[str, dict[str, str]] = {}
        self.aliases: dict[str, str] = {}
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            for key, item in data.get("phrases", {}).items():
                self.phrases[key] = item.get("forms", {})
                for alias in item.get("match", []) + list(item.get("forms", {}).values()):
                    self.aliases[self._norm(alias)] = key

    @staticmethod
    def _norm(text: str) -> str:
        return re.sub(r"[\s.!?¡¿,;:«»\"'’]+", " ", text.lower()).strip()

    def lookup(self, text: str, tgt: str) -> str | None:
        key = self.aliases.get(self._norm(text))
        if not key:
            return None
        form = self.phrases.get(key, {}).get(short_code(tgt))
        if not form:
            return text.strip()                    # sin forma revisada: la palabra original
        end = text.strip()[-1:] if text.strip()[-1:] in ".!?" else ""
        return form + end


# ---------------------------------------------------------------------------
# Motores
# ---------------------------------------------------------------------------
Emit = Callable[[dict[str, str]], None]


class _Backend:
    name = "?"

    def translate_many(self, text: str, src: str, targets: list[str]) -> dict[str, str]:
        raise NotImplementedError

    def translate_stream(self, text: str, src: str, targets: list[str], emit: Emit, busy: bool = False) -> None:
        """Llama a `emit` con cada idioma en cuanto está. NLLB los termina todos a la vez."""
        emit(self.translate_many(text, src, targets))


class LazyBackend(_Backend):
    """
    Carga el motor de verdad en segundo plano: la página abre al momento y dice qué está pasando,
    en vez de parecer caída mientras se leen las librerías y el modelo.
    """

    def __init__(self, name: str, load: Callable[[], _Backend], tries: int = 3, pause: float = 2.0):
        self.name = name
        self.state, self.error = "loading", ""
        self._load, self._tries, self._pause = load, tries, pause
        self._real: _Backend | None = None
        self.done = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="carga-traductor", daemon=True).start()

    def _run(self) -> None:
        for n in range(1, self._tries + 1):
            try:
                self._real = self._load()
                self.state, self.error = "ready", ""
                break
            except (Exception, SystemExit) as exc:  # noqa: BLE001
                self.error = str(exc)[:200] or type(exc).__name__
                log.error("El traductor no se pudo cargar: %s", self.error)
                # Un archivo que no se deja leer (iCloud) puede llegar a la segunda; lo demás no se arregla solo
                if not isinstance(exc, OSError) or isinstance(exc, FileNotFoundError) or n == self._tries:
                    self.state = "error"
                    break
                time.sleep(self._pause)
        self.done.set()

    def translate_many(self, text: str, src: str, targets: list[str]) -> dict[str, str]:
        if self._real is None:
            raise RuntimeError("el traductor se está cargando" if self.state == "loading"
                               else f"el traductor no arrancó: {self.error}")
        return self._real.translate_many(text, src, targets)


class Ct2Backend(_Backend):
    """CTranslate2 + modelo convertido a int8: el más rápido en procesador."""
    name = "nllb-ct2"

    def __init__(self, model_dir: Path, beams: int = 2, threads: int = 4, device: str = "cpu"):
        import ctranslate2
        from transformers import AutoTokenizer
        quiet_transformers()
        ctranslate2.set_log_level(logging.ERROR)          # sin consejos en la consola
        # cpu: int8 (el más ligero). mps (tarjeta gráfica de Apple, experimental en CTranslate2):
        # el tipo lo elige CTranslate2. Ojo: en mps compite con Whisper por la tarjeta gráfica.
        self.translator = ctranslate2.Translator(str(model_dir), device=device,
                                                 compute_type="int8" if device == "cpu" else "auto",
                                                 inter_threads=1, intra_threads=threads)
        self.name = f"nllb-ct2-{device}"
        self.tok = load_with_cache(HF_MODEL, lambda: AutoTokenizer.from_pretrained(
            HF_MODEL, revision=revision_for(HF_MODEL, weights=False)), weights=False)
        self.beams = beams

    def translate_many(self, text: str, src: str, targets: list[str]) -> dict[str, str]:
        self.tok.src_lang = ALL_LANGUAGES[src][0]
        # NLLB traduce oraciones: si recibe varias juntas, a veces se salta alguna. Van una a una, en el mismo lote
        sources = [self.tok.convert_ids_to_tokens(self.tok.encode(s)) for s in split_sentences(text) or [text]]
        codes = [ALL_LANGUAGES[t][0] for t in targets]
        # Una sola llamada para todos los idiomas: se procesan juntos (lote)
        results = self.translator.translate_batch(
            [s for _ in codes for s in sources], target_prefix=[[c] for c in codes for _ in sources],
            beam_size=self.beams, max_decoding_length=256, repetition_penalty=1.1)
        parts: dict[str, list[str]] = {t: [] for t in targets}
        for i, r in enumerate(results):
            t, code = targets[i // len(sources)], codes[i // len(sources)]
            hyp = r.hypotheses[0]
            if hyp and hyp[0] == code:
                hyp = hyp[1:]
            parts[t].append(self.tok.decode(self.tok.convert_tokens_to_ids(hyp), skip_special_tokens=True).strip())
        return {t: ("" if t in ("zh", "ja") else " ").join(p for p in ps if p) for t, ps in parts.items()}


class HfBackend(_Backend):
    """transformers directamente: sin conversión, pero más lento. Reserva por si CTranslate2 falla."""
    name = "nllb-transformers"

    def __init__(self, beams: int = 2):
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
        quiet_transformers()
        self.tok, self.model = load_with_cache(HF_MODEL, lambda: (
            AutoTokenizer.from_pretrained(HF_MODEL, revision=revision_for(HF_MODEL)),
            AutoModelForSeq2SeqLM.from_pretrained(HF_MODEL, revision=revision_for(HF_MODEL))))
        self.model.eval()
        self.beams = beams

    def translate_many(self, text: str, src: str, targets: list[str]) -> dict[str, str]:
        import torch
        self.tok.src_lang = ALL_LANGUAGES[src][0]
        inputs = self.tok(text, return_tensors="pt")
        out = {}
        with torch.inference_mode():
            for t in targets:
                gen = self.model.generate(**inputs, num_beams=self.beams, max_new_tokens=256,
                                          forced_bos_token_id=self.tok.convert_tokens_to_ids(ALL_LANGUAGES[t][0]))
                out[t] = self.tok.batch_decode(gen, skip_special_tokens=True)[0].strip()
        return out


class FakeBackend(_Backend):
    """Para pruebas: «traduce» poniendo el idioma delante. No descarga nada."""
    name = "fake"

    def __init__(self, delay: float = 0.0):
        self.delay = delay
        self.calls: list[tuple[str, str, list[str]]] = []

    def translate_many(self, text: str, src: str, targets: list[str]) -> dict[str, str]:
        self.calls.append((text, src, list(targets)))
        if self.delay:
            time.sleep(self.delay)
        return {t: f"[{t}] {text}" for t in targets}


# ---------------------------------------------------------------------------
# Ollama (TranslateGemma) para los idiomas principales, NLLB de respaldo
# ---------------------------------------------------------------------------
OLLAMA = "http://127.0.0.1:11434"
# Nombres en inglés: así los pide la plantilla oficial de TranslateGemma
ENGLISH_NAMES = {
    "en": "English", "zh": "Chinese", "hi": "Hindi", "es": "Spanish", "ar": "Arabic", "fr": "French",
    "bn": "Bengali", "pt": "Portuguese", "id": "Indonesian", "ur": "Urdu", "ru": "Russian",
    "de": "German", "ja": "Japanese", "mr": "Marathi", "vi": "Vietnamese", "it": "Italian",
    "tr": "Turkish", "uk": "Ukrainian", "fa": "Persian", "ti": "Tigrinya", "pl": "Polish",
}
# Plantilla recomendada para TranslateGemma (Google, enero de 2026): un solo mensaje del usuario,
# idiomas con su código, y dos líneas en blanco antes del texto.
TG_PROMPT = (
    "You are a professional {sl} ({sc}) to {tl} ({tc}) translator. Your goal is to accurately convey "
    "the meaning and nuances of the original {sl} text while adhering to {tl} grammar, vocabulary, "
    "and cultural sensitivities.\n"
    "Produce only the {tl} translation, without any additional explanations or commentary. "
    "Please translate the following {sl} text into {tl}:\n\n\n{text}"
)


def tg_prompt(text: str, src: str, tgt: str) -> str:
    return TG_PROMPT.format(sl=ENGLISH_NAMES[src], sc=src, tl=ENGLISH_NAMES[tgt], tc=tgt, text=text.strip())


def clean_llm_output(raw: str, source: str) -> str:
    """Primera respuesta útil del modelo, sin comillas ni prefijos. Vacía si no parece una traducción."""
    t = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL | re.IGNORECASE).strip()
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    t = " ".join(lines).strip().strip("\"'«»“”`*").strip()
    t = re.sub(r"^(translation|traducción|übersetzung)\s*:\s*", "", t, flags=re.IGNORECASE)
    if not t or len(t) > 3 * len(source) + 40:          # vacía o se ha puesto a explicar
        return ""
    return t


def _post_json(url: str, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:          # noqa: S310 (solo 127.0.0.1)
        return json.loads(r.read().decode("utf-8"))


def _get_json(url: str, timeout: float) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:          # noqa: S310
        return json.loads(r.read().decode("utf-8"))


class OllamaTranslator:
    """Una frase, un idioma, por la API local de Ollama. Lanza una excepción si falla."""

    def __init__(self, model: str = "translategemma", base: str = OLLAMA, timeout: float = 4.0,
                 post=_post_json, get=_get_json):
        self.model = model
        self.base = base
        self.timeout = timeout
        self._post = post
        self._get = get

    def status(self) -> tuple[bool, str]:
        """¿Ollama arrancado y el modelo descargado?"""
        try:
            data = self._get(f"{self.base}/api/tags", 3.0)
        except Exception:  # noqa: BLE001
            return False, "Ollama no está arrancado. Ábrelo (o ejecuta «ollama serve»)."
        names = {m.get("name", "") for m in data.get("models", [])}
        if self.model in names or f"{self.model}:latest" in names:
            return True, ""
        return False, f"Falta el modelo. Ejecuta: ollama pull {self.model}"

    def translate(self, text: str, src: str, tgt: str, timeout: float | None = None) -> str:
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": tg_prompt(text, src, tgt)}],
            "stream": False,
            "keep_alive": "30m",        # cargado durante todo el culto
            "options": {"temperature": 0, "num_predict": 256, "num_ctx": 1024},
        }
        data = self._post(f"{self.base}/api/chat", body, timeout or self.timeout)
        out = clean_llm_output(data.get("message", {}).get("content", ""), text)
        if not out:
            raise ValueError("respuesta vacía o no parece una traducción")
        return out


class HybridBackend(_Backend):
    """
    Los idiomas de `llm_langs` los traduce Ollama (en paralelo); el resto, NLLB a la vez.
    Si Ollama falla o no contesta antes de `timeout`, esos idiomas los traduce NLLB.
    Tras 3 fallos seguidos se deja de preguntar a Ollama durante 60 s (no retrasar cada frase).
    """

    def __init__(self, fallback: _Backend | None, llm: OllamaTranslator, llm_langs: list[str],
                 timeout: float = 4.0, parallel: int = 2):
        self.fallback = fallback
        self.llm = llm
        self.llm_langs = [short_code(c) for c in llm_langs if short_code(c) in ENGLISH_NAMES]
        self.timeout = timeout
        self._pool = ThreadPoolExecutor(max_workers=max(1, parallel), thread_name_prefix="ollama")
        self.failures = 0               # seguidos
        self.total_failures = 0
        self.llm_used = 0
        self._paused_until = 0.0
        base = fallback.name if fallback else "sin-nllb"
        self.name = f"{base}+ollama-{llm.model}[{','.join(self.llm_langs)}]"

    def _llm_available(self) -> bool:
        return time.monotonic() >= self._paused_until

    def _failed(self, tgt: str, exc: Exception) -> None:
        self.failures += 1
        self.total_failures += 1
        log.warning("Ollama no tradujo a %s (%s): lo traduce NLLB", tgt, str(exc)[:80] or type(exc).__name__)
        if self.failures >= 3:
            self._paused_until = time.monotonic() + 60
            self.failures = 0
            log.warning("Ollama falla seguido: 60 s solo con NLLB")

    def translate_many(self, text: str, src: str, targets: list[str]) -> dict[str, str]:
        out: dict[str, str] = {}
        self.translate_stream(text, src, targets, out.update)
        return out

    def translate_stream(self, text: str, src: str, targets: list[str], emit: Emit, busy: bool = False) -> None:
        """Lo de NLLB sale en cuanto está, sin esperar a Ollama. `busy`: hay cola, solo NLLB."""
        use_llm = self._llm_available() and src in ENGLISH_NAMES and not (busy and self.fallback)
        llm_t = [t for t in targets if use_llm and t in self.llm_langs]
        rest = [t for t in targets if t not in llm_t]
        deadline = time.monotonic() + self.timeout
        futures = {t: self._pool.submit(self.llm.translate, text, src, t, self.timeout) for t in llm_t}
        if rest and self.fallback:
            emit(self.fallback.translate_many(text, src, rest))
        failed = []
        for t, fut in futures.items():
            try:
                emit({t: fut.result(timeout=max(0.0, deadline - time.monotonic()))})
                self.failures = 0
                self.llm_used += 1
            except Exception as exc:  # noqa: BLE001  (incluye el tiempo agotado)
                self._failed(t, exc)
                failed.append(t)
        if failed and self.fallback:
            emit(self.fallback.translate_many(text, src, failed))


def parse_langs(value: str) -> list[str]:
    return [c for c in (short_code(x.strip()) for x in (value or "").split(",")) if c]


def load_hybrid(fallback: _Backend | None, llm_langs: str, model: str = "translategemma",
                timeout: float = 4.0, base: str = OLLAMA, check: bool = True) -> _Backend | None:
    """NLLB + Ollama para `llm_langs` (p. ej. "es,en"). Sin idiomas o sin Ollama: queda NLLB solo."""
    langs = parse_langs(llm_langs)
    if not langs:
        return fallback
    llm = OllamaTranslator(model, base=base, timeout=timeout)
    if check:
        ok, msg = llm.status()
        if not ok:
            log.warning("Traducción con Ollama desactivada: %s Se sigue solo con NLLB.", msg)
            return fallback
    return HybridBackend(fallback, llm, langs, timeout=timeout)


def load_backend(kind: str = "auto", model_dir: Path = CT2_DIR, beams: int = 2, threads: int = 4,
                 device: str = "cpu") -> _Backend | None:
    """auto: CTranslate2 si está instalado y convertido; si no, ninguno (se avisa cómo activarlo)."""
    if kind == "off":
        return None
    if kind == "fake":
        return FakeBackend()
    if kind in ("auto", "ct2"):
        try:
            import ctranslate2  # noqa: F401
            if (model_dir / "model.bin").exists():
                return Ct2Backend(model_dir, beams, threads, device)
            msg = f"no está convertido el modelo NLLB en {model_dir}"
        except ImportError:
            msg = "falta ctranslate2"
        if kind == "ct2":
            raise SystemExit(f"Traducción NLLB: {msg}. Ejecuta una vez:  bash tools/setup_nllb.sh")
        log.info("Traducción en el servidor desactivada (%s). Para activarla: bash tools/setup_nllb.sh", msg)
        return None
    if kind == "transformers":
        return HfBackend(beams)
    raise ValueError(f"motor de traducción desconocido: {kind}")


def lazy_backend(kind: str = "auto", model_dir: Path = CT2_DIR, beams: int = 2, threads: int = 4,
                 device: str = "cpu") -> _Backend | None:
    """Como load_backend, pero sin esperar: aquí solo se mira si está instalado (no se carga nada)."""
    installed = importlib.util.find_spec("ctranslate2") and (model_dir / "model.bin").exists()
    if kind == "transformers" or (kind in ("auto", "ct2") and installed):
        name = "nllb-transformers" if kind == "transformers" else f"nllb-ct2-{device}"
        return LazyBackend(name, lambda: load_backend(kind, model_dir, beams, threads, device))
    return load_backend(kind, model_dir, beams, threads, device)


class TranslationService:
    """
    Lo que usa el servidor: glosario + frases fijas + motor, en UN hilo propio
    (las frases salen en orden y Whisper nunca espera por la traducción).
    """

    def __init__(self, backend: _Backend, glossary: Glossary | None = None, fixed: FixedPhrases | None = None):
        self.backend = backend
        self.glossary = glossary or Glossary()
        self.fixed = fixed or FixedPhrases()
        self._pool = self._new_pool()
        self.abandoned = 0              # traducciones que nunca terminaron (su hilo sigue ocupado)
        self.busy = False               # hay frases en espera: solo el motor rápido

    @staticmethod
    def _new_pool() -> ThreadPoolExecutor:
        return ThreadPoolExecutor(max_workers=1, thread_name_prefix="nllb")

    @property
    def name(self) -> str:
        return self.backend.name

    @property
    def _lazy(self) -> LazyBackend | None:
        base = getattr(self.backend, "fallback", None) or self.backend
        return base if isinstance(base, LazyBackend) else None

    @property
    def state(self) -> str:
        """loading · ready · error"""
        cloud = getattr(self.backend, "available", None)      # con Azure se traduce ya, sin esperar al modelo del Mac
        return "ready" if cloud and cloud() else self._lazy.state if self._lazy else "ready"

    @property
    def error(self) -> str:
        return self._lazy.error if self._lazy else ""

    async def load(self) -> bool:
        """Carga el motor en segundo plano, si hace falta. True = listo."""
        if self._lazy and not self._lazy.done.is_set():
            self._lazy.start()
            while not self._lazy.done.is_set():
                await asyncio.sleep(0.1)
        return self.state == "ready"

    def translate_sync(self, text: str, src: str, targets: list[str], emit: Emit | None = None) -> dict[str, str]:
        """Todos los idiomas. Con `emit`, además avisa de cada uno en cuanto está."""
        src = short_code(src)
        targets = clean_targets(targets, src)
        if not text.strip() or not targets or src not in ALL_LANGUAGES:
            return {}
        out: dict[str, str] = {}

        def ready(result: dict[str, str]) -> None:
            out.update(result)
            if emit and result:
                emit(result)
        # Frases fijas primero; el resto se agrupa por texto de entrada (el glosario lo cambia por destino)
        groups: dict[str, list[str]] = {}
        for t in targets:
            fixed = self.fixed.lookup(text, t)
            if fixed is not None:
                out[t] = fixed
                continue
            groups.setdefault(self.glossary.apply(text, src, t), []).append(t)
        if out and emit:
            emit(dict(out))
        for source_text, tgts in groups.items():
            self.backend.translate_stream(source_text, src, tgts, ready, busy=self.busy)
        return {t: out[t] for t in targets if t in out}

    async def translate(self, text: str, src: str, targets: list[str], timeout: float | None = None,
                        on_result: Callable[[dict[str, str], float], None] | None = None,
                        ) -> tuple[dict[str, str], float]:
        """
        Traduce en su hilo. `on_result` recibe cada idioma en cuanto está; también los que lleguen
        después de agotarse `timeout` (la frase ya se mostró sin traducir y así se corrige).
        """
        t0 = time.monotonic()
        loop = asyncio.get_running_loop()

        def emit(result: dict[str, str]) -> None:
            if on_result:
                try:
                    loop.call_soon_threadsafe(on_result, dict(result), time.monotonic() - t0)
                except RuntimeError:            # el servidor ya se cerró
                    pass
        job = self._pool.submit(self.translate_sync, text, src, targets, emit)
        waiting = asyncio.wrap_future(job)
        done, _ = await asyncio.wait({waiting}, timeout=timeout)
        if not done:
            # El hilo no se puede parar: se deja terminar solo y las frases siguientes usan otro
            self.abandoned += 1
            job.add_done_callback(self._finished_late)
            self._pool.shutdown(wait=False)
            self._pool = self._new_pool()
            raise asyncio.TimeoutError
        result = waiting.result()
        await asyncio.sleep(0)                  # que salgan los avisos de on_result antes de volver
        return result, time.monotonic() - t0

    def _finished_late(self, job) -> None:
        self.abandoned -= 1
        if not job.cancelled() and job.exception():
            log.warning("La traducción atrasada terminó con error: %s", job.exception())
