"""
Traductor de Azure (opcional: --traducir-con azure), con el traductor del Mac de reserva.

  - Sale del Mac el TEXTO transcrito de la prédica (nunca el audio) hacia Microsoft.
  - Una petición por entrega con todos los idiomas a la vez. El plan gratuito cuenta caracteres × idiomas.
  - Si falla, tarda, no hay internet o se acaba lo gratuito del mes, traduce NLLB en el Mac.
La clave está en el Llavero del Mac (azure-translator-key) o en AZURE_TRANSLATOR_KEY; nunca en el proyecto.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.request
from pathlib import Path
from typing import Callable

from cloud_voice import load_key
from net import tls_context
from translate import _Backend

log = logging.getLogger("whisper-server")

URL = "https://api.cognitive.microsofttranslator.com/translate?api-version=3.0"
CODES = {"zh": "zh-Hans"}          # los demás idiomas de la app se llaman igual en Azure
MONTH_LIMIT = 1_950_000            # el plan gratuito da 2.000.000: se deja un margen
TIMEOUT = 5.0
FAILS, PAUSE = 3, 60.0

Post = Callable[[str, bytes], object]


class _Azure:
    def __init__(self, key: str, region: str):
        self.headers = {"Ocp-Apim-Subscription-Key": key, "Ocp-Apim-Subscription-Region": region,
                        "Content-Type": "application/json; charset=UTF-8", "User-Agent": "traductor"}
        self.context = tls_context()

    def __call__(self, url: str, body: bytes) -> object:
        req = urllib.request.Request(url, body, self.headers)
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=self.context) as r:
            return json.load(r)


class AzureBackend(_Backend):
    def __init__(self, post: Post, fallback: _Backend | None, usage_file: Path, limit: int = MONTH_LIMIT,
                 clock: Callable[[], float] = time.monotonic):
        self.post, self.fallback, self.usage_file, self.limit, self.clock = post, fallback, usage_file, limit, clock
        self.name = "azure" + (f"+{fallback.name}" if fallback else "")
        self.failures, self._paused_until = 0, -1e9
        self.why = ""                                    # por qué no se usa ahora mismo
        self.month, self.used = self._read()

    # --- gasto del mes ---
    @staticmethod
    def _this_month() -> str:
        return time.strftime("%Y-%m", time.gmtime())

    def _read(self) -> tuple[str, int]:
        try:
            d = json.loads(self.usage_file.read_text(encoding="utf-8"))
            if d["month"] == self._this_month():
                return d["month"], int(d["chars"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return self._this_month(), 0

    def _spend(self, n: int) -> None:
        self.used += n
        try:
            tmp = self.usage_file.with_name(self.usage_file.name + ".tmp")
            tmp.write_text(json.dumps({"month": self.month, "chars": self.used}), encoding="utf-8")
            tmp.replace(self.usage_file)
        except OSError as exc:
            log.warning("No se pudo anotar el gasto del traductor: %s", exc)

    def stats(self) -> dict:
        return {"used": self.used, "limit": self.limit, "off": self.why}

    # --- traducir ---
    def available(self, cost: int = 0) -> bool:
        if self.month != self._this_month():
            self.month, self.used, self.why = self._this_month(), 0, ""
        if self.used + cost > self.limit:
            self.why = "se acabó lo gratuito de este mes"
            return False
        return self.clock() >= self._paused_until

    def _ask(self, text: str, src: str, targets: list[str]) -> dict[str, str]:
        url = URL + f"&from={CODES.get(src, src)}" + "".join(f"&to={CODES.get(t, t)}" for t in targets)
        data = self.post(url, json.dumps([{"Text": text}], ensure_ascii=False).encode("utf-8"))
        got = [x["text"].strip() for x in data[0]["translations"]]
        if len(got) != len(targets) or not all(got):
            raise ValueError("respuesta incompleta")
        return dict(zip(targets, got))

    def translate_many(self, text: str, src: str, targets: list[str]) -> dict[str, str]:
        cost = len(text) * len(targets)
        if self.available(cost):
            try:
                out = self._ask(text, src, targets)
                self._spend(cost)
                self.failures, self.why = 0, ""
                return out
            except Exception as exc:  # noqa: BLE001  (sin internet, clave rechazada, respuesta rara…)
                self.failures += 1
                # Solo el tipo o el código: nunca la clave ni el texto de la prédica
                why = f"error {exc.code}" if hasattr(exc, "code") else type(exc).__name__
                log.warning("Azure no tradujo (%s): traduce el Mac", why)
                if self.failures >= FAILS or getattr(exc, "code", 0) in (401, 403, 429):
                    self.failures, self.why = 0, why
                    self._paused_until = self.clock() + PAUSE
        if self.fallback is None:
            raise RuntimeError(f"Azure no está disponible ({self.why or 'fallo pasajero'}) y no hay traductor en el Mac")
        return self.fallback.translate_many(text, src, targets)


def build(args, fallback: _Backend | None, data_dir: Path) -> _Backend | None:
    """El traductor de Azure delante del del Mac, o el del Mac solo si no se pidió o falta la clave."""
    if args.traducir_con != "azure" or args.translate == "off":
        return fallback
    key = load_key("azure-translator-key", "AZURE_TRANSLATOR_KEY")
    if not key:
        log.warning("Traductor de Azure: falta la clave (Llavero: azure-translator-key). Traduce el Mac")
        return fallback
    return AzureBackend(_Azure(key, args.traductor_region), fallback, data_dir / ".traductor-gasto.json")
