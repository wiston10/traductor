"""
Qué versión exacta de cada modelo se usa y si ya está en este ordenador.

  - Si el modelo ya está descargado, se usa tal cual y sin preguntar nada por internet:
    arranca sin conexión y Hugging Face no se entera de cada arranque.
  - Si hay que descargarlo, se pide la versión anotada aquí, no «la última»: un cambio del
    autor no puede alterar la transcripción de un domingo para otro.

Versiones anotadas en diciembre de 2026 desde la ficha pública de cada modelo.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

REVISIONS = {
    "Flurin17/whisper-large-v3-turbo-swiss-german": "16a4f2c3f4d114f871f9ccd01f44ea53d4ff9778",
    "openai/whisper-large-v3-turbo": "41f01f3fe87f28c78e2fbf8b568835947dd65ed9",
    "facebook/nllb-200-distilled-600M": "f8d333a098d19b4fd9a8b18f94170487ad3f821d",
}
WEIGHTS = ("*.safetensors", "*.bin", "*.npz")


def cache_dir() -> Path:
    """Donde Hugging Face guarda los modelos (sin importar su biblioteca, que lee la configuración al cargarse)."""
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"]).expanduser()
    home = os.environ.get("HF_HOME") or Path(os.environ.get("XDG_CACHE_HOME", "~/.cache")) / "huggingface"
    return Path(home).expanduser() / "hub"


def _complete(folder: Path, weights: bool) -> bool:
    return (folder / "config.json").exists() and (
        not weights or any(p.exists() for pat in WEIGHTS for p in folder.glob(pat)))


def cached_revision(model: str, weights: bool = True) -> tuple[bool, str | None]:
    """(¿está descargado?, versión que hay que pedir para usar esa copia; None = la de siempre)."""
    base = cache_dir() / f"models--{model.replace('/', '--')}"
    try:
        main = (base / "refs" / "main").read_text(encoding="utf-8").strip()
        if main and _complete(base / "snapshots" / main, weights):
            return True, None
    except OSError:
        pass
    pinned = REVISIONS.get(model)
    if pinned and _complete(base / "snapshots" / pinned, weights):
        return True, pinned
    return False, None


def revision_for(model: str, weights: bool = True) -> str | None:
    cached, revision = cached_revision(model, weights)
    return revision if cached else REVISIONS.get(model)


def _set_offline(on: bool) -> None:
    if on:
        os.environ["HF_HUB_OFFLINE"] = "1"
    else:
        os.environ.pop("HF_HUB_OFFLINE", None)
    constants = sys.modules.get("huggingface_hub.constants")
    if constants is not None:                 # ya estaba cargada: leyó el valor anterior
        constants.HF_HUB_OFFLINE = on


def go_offline_if_ready(model: str, weights: bool = True) -> bool:
    """Si el modelo está descargado, no preguntar nada por internet. Llamar ANTES de cargarlo."""
    if os.environ.get("HF_HUB_OFFLINE") == "1":
        return False                          # lo decidió la persona: no tocarlo
    ready = os.path.isdir(model) or cached_revision(model, weights)[0]
    if ready:
        _set_offline(True)
    return ready


def quiet_transformers() -> None:
    """Calla los consejos técnicos de transformers (no son errores)."""
    try:
        from transformers.utils import logging as hf_logging
        hf_logging.set_verbosity_error()
    except Exception:  # noqa: BLE001
        pass


def load_with_cache(model: str, load, weights: bool = True):
    """
    Ejecuta `load()` sin conexión si el modelo ya está descargado. Si aun así falta algún
    archivo (descarga incompleta), lo repite con conexión en vez de fallar.
    """
    ours = go_offline_if_ready(model, weights)
    try:
        return load()
    except Exception:
        if not ours:
            raise
        _set_offline(False)
        return load()
    finally:
        if ours:
            _set_offline(False)
