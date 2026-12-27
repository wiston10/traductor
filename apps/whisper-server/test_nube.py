#!/usr/bin/env python3
"""Pruebas del traductor de Azure (simulado: sin internet, sin clave y sin gastar nada)."""
import json
import tempfile
from pathlib import Path


class _Http(Exception):
    def __init__(self, code):
        self.code = code


def _azure(fail=None, limit=10_000, folder=None, fallback=True):
    import cloud_translate as C
    import translate as T
    state = {"fail": fail, "calls": [], "now": 0.0}

    def post(url, body):
        state["calls"].append((url, json.loads(body)))
        if state["fail"]:
            raise state["fail"]
        langs = [p[3:] for p in url.split("&") if p.startswith("to=")]
        return [{"translations": [{"text": f"{lang}!", "to": lang} for lang in langs]}]
    b = C.AzureBackend(post, T.FakeBackend() if fallback else None,
                       Path(folder or tempfile.mkdtemp()) / ".traductor-gasto.json", limit, clock=lambda: state["now"])
    return b, state


def test_una_peticion_con_todos_los_idiomas():
    b, s = _azure()
    assert b.translate_many("Gott ist gut.", "de", ["es", "zh"]) == {"es": "es!", "zh": "zh-Hans!"}
    assert len(s["calls"]) == 1 and s["calls"][0][1] == [{"Text": "Gott ist gut."}] and b.used == 26


def test_si_azure_falla_traduce_el_mac():
    b, s = _azure(fail=OSError("sin internet"))
    for _ in range(5):
        assert b.translate_many("Hallo", "de", ["es"]) == {"es": "[es] Hallo"}
    assert len(s["calls"]) == 3 and b.used == 0 and b.stats()["off"]          # tras 3 fallos descansa
    s["fail"], s["now"] = None, 61.0
    assert b.translate_many("Hallo", "de", ["es"]) == {"es": "es!"} and not b.stats()["off"]
    b, s = _azure(fail=_Http(401))
    b.translate_many("Hallo", "de", ["es"]), b.translate_many("Hallo", "de", ["es"])
    assert len(s["calls"]) == 1                                               # clave rechazada: no insiste


def test_no_pasa_de_lo_gratuito():
    folder = tempfile.mkdtemp()
    b, s = _azure(limit=8, folder=folder)
    assert b.translate_many("Hallo", "de", ["es"]) == {"es": "es!"}
    assert b.translate_many("Hallo", "de", ["es"]) == {"es": "[es] Hallo"} and len(s["calls"]) == 1
    assert _azure(folder=folder)[0].used == 5                                 # se recuerda tras un reinicio


def test_traduce_mientras_el_mac_carga_su_modelo():
    import translate as T
    b, _ = _azure()
    b.fallback = T.LazyBackend("nllb", T.FakeBackend)
    service = T.TranslationService(b)
    assert service.state == "ready" and service.translate_sync("Hallo", "de", ["es"]) == {"es": "es!"}
