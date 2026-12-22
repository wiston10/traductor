#!/usr/bin/env python3
"""Pruebas de la traducción (sin descargar el modelo NLLB: motor simulado)."""
import asyncio
import time

import translate as T


def test_quince_idiomas():
    assert len(T.LANGUAGES) == 15
    assert "de" in T.LANGUAGES and "es" in T.LANGUAGES and "zh" in T.LANGUAGES
    assert all("_" in code for code, _name in T.ALL_LANGUAGES.values())


def test_idiomas_pedidos():
    # Sin el de origen, sin repetidos, sin desconocidos, con variantes de región
    assert T.clean_targets(["es", "de", "es", "xx", "pt-BR", "EN"], "de-CH") == ["es", "pt", "en"]
    assert T.clean_targets(list(T.LANGUAGES), "es") == [c for c in T.LANGUAGES if c != "es"]
    assert len(T.clean_targets(list(T.ALL_LANGUAGES), "de")) == T.MAX_TARGETS


def test_glosario_biblico():
    g = T.Glossary()
    assert g.size("de", "es") > 100                       # el glosario generado de las Biblias
    out = g.apply("Wir feiern heute das Abendmahl.", "de", "es")
    assert "Santa Cena" in out
    assert g.apply("Wir feiern heute das Abendmahl.", "de", "zh") == "Wir feiern heute das Abendmahl."   # sin glosario
    assert g.size("es", "de") == 0


def test_glosario_propio_y_palabras_ambiguas():
    g = T.Glossary()
    assert g.apply("Der Bus kommt.", "de", "es") == "Der Bus kommt."            # no es Buz
    assert g.apply("Le pont de Bâle", "fr", "es") == "Le pont de Bâle"          # no es el Ponto
    assert g.apply("Christmas Eve. Eve ate.", "en", "es") == "Christmas Eve. Eva ate."
    assert g.apply("they are gentils and AI", "fr", "es") == "they are gentils and AI"
    assert "Santa Cena" in g.apply("Das ABENDMAHL.", "de", "es")
    n = g.set_user({"de>es": {"Pfarrei": "parroquia", "Abendmahl": "Cena del Señor"},
                    "mal": {"a": "b"}, "de>fr": {"x": 3}}, True)
    assert n == 2
    assert g.apply("Das Abendmahl in der pfarrei.", "de", "es") == "Das Cena del Señor in der parroquia."
    g.set_user({}, False)                                    # glosario bíblico desactivado en la página
    assert g.apply("Das Abendmahl.", "de", "es") == "Das Abendmahl."
    assert g.set_user("basura") == 0 and "Santa Cena" in g.apply("Das Abendmahl.", "de", "es")


def test_cada_idioma_sale_en_cuanto_esta():
    fake = _FakeOllama(delay=0.15)
    hib = T.HybridBackend(T.FakeBackend(), T.OllamaTranslator(post=fake.post, get=fake.get), ["es"], timeout=2)
    svc = T.TranslationService(hib)
    got = []

    async def run():
        return await svc.translate("Gott ist treu.", "de", ["es", "en"], on_result=lambda r, t: got.append((sorted(r), t)))
    out, _took = asyncio.run(run())
    assert sorted(out) == ["en", "es"] and [g[0] for g in got] == [["en"], ["es"]], got
    assert got[0][1] < 0.1 < got[1][1]                       # NLLB no espera a Ollama
    svc.busy = True                                          # con cola, solo el motor rápido
    n = len(fake.bodies)
    assert svc.translate_sync("Hallo du.", "de", ["es"]) == {"es": "[es] Hallo du."} and len(fake.bodies) == n


def test_traduccion_que_no_contesta():
    svc = T.TranslationService(T.FakeBackend(delay=0.4))
    late = []

    async def run():
        try:
            await svc.translate("Eins.", "de", ["es"], timeout=0.1, on_result=lambda r, _t: late.append(r))
            raise AssertionError("debía agotar el tiempo")
        except asyncio.TimeoutError:
            pass
        assert svc.abandoned == 1
        await asyncio.sleep(0.5)
    asyncio.run(run())
    assert late == [{"es": "[es] Eins."}] and svc.abandoned == 0        # llega tarde, pero llega


def test_frases_fijas():
    f = T.FixedPhrases()
    assert f.lookup("Amen.", "es") == "Amén."
    assert f.lookup("amen", "pt") == "Amém"
    assert f.lookup("Halleluja!", "en") == "Hallelujah!"
    assert f.lookup("Amen.", "zh") == "阿们."
    assert f.lookup("Amen.", "hi") == "Amen."              # sin forma revisada: la palabra tal cual, sin traducir
    assert f.lookup("Amen, so sei es.", "es") is None     # solo si la frase entera es la fórmula


def test_servicio_con_motor_simulado():
    fake = T.FakeBackend()
    svc = T.TranslationService(fake)
    out = svc.translate_sync("Wir feiern das Abendmahl.", "de-CH", ["es", "en", "de", "zh"])
    assert list(out) == ["es", "en", "zh"]                 # el alemán es el original: no se traduce
    assert out["es"] == "[es] Wir feiern das Santa Cena."  # glosario aplicado solo hacia el español
    assert out["en"] == "[en] Wir feiern das Abendmahl."
    # en y zh comparten texto de entrada: UNA llamada para los dos (lote)
    assert len(fake.calls) == 2 and sorted(fake.calls[1][2]) == ["en", "zh"]
    amen = svc.translate_sync("Amen.", "de", ["es", "zh", "hi"])
    assert amen == {"es": "Amén.", "zh": "阿们.", "hi": "Amen."}       # nunca pasa por el traductor
    assert svc.translate_sync("", "de", ["es"]) == {}
    assert svc.translate_sync("Hallo", "de", []) == {}


def test_servicio_asincrono_en_orden():
    svc = T.TranslationService(T.FakeBackend(delay=0.01))

    async def run():
        res = await asyncio.gather(*(svc.translate(f"Satz {i}", "de", ["es"]) for i in range(5)))
        return [r[0]["es"] for r in res]
    assert asyncio.run(run()) == [f"[es] Satz {i}" for i in range(5)]


def test_sin_nllb_instalado_queda_desactivado():
    assert T.load_backend("off") is None
    assert T.load_backend("fake").name == "fake"
    # «auto» sin el modelo convertido: desactivada, sin romper el arranque
    from pathlib import Path
    assert T.load_backend("auto", model_dir=Path("/no/existe")) is None


class _FakeOllama:
    """Simula la API de Ollama: responde «<tgt>: texto» o falla / tarda según se pida."""

    def __init__(self, fail=(), delay=0.0, models=("translategemma:latest",)):
        self.fail, self.delay, self.models = set(fail), delay, models
        self.bodies = []

    def post(self, url, body, timeout):
        import time as _t
        self.bodies.append(body)
        prompt = body["messages"][0]["content"]
        tgt = prompt.split(" translator.")[0].split("(")[-1].rstrip(")")
        if self.delay:
            _t.sleep(min(self.delay, timeout))
            if self.delay > timeout:
                raise TimeoutError("timed out")
        if tgt in self.fail:
            raise ConnectionError("Ollama caído")
        text = prompt.rsplit("\n\n\n", 1)[1]
        return {"message": {"content": f"\"{tgt}: {text}\"\n"}}

    def get(self, url, timeout):
        return {"models": [{"name": m} for m in self.models]}


def test_plantilla_translategemma():
    p = T.tg_prompt(" Gott ist treu. ", "de", "es")
    assert p.startswith("You are a professional German (de) to Spanish (es) translator.")
    assert p.endswith("Spanish:\n\n\nGott ist treu.")
    assert set(T.ENGLISH_NAMES) >= set(T.ALL_LANGUAGES)
    assert T.clean_llm_output("«Dios es fiel.»\n", "Gott ist treu.") == "Dios es fiel."
    assert T.clean_llm_output("Translation: Dios es fiel.", "Gott ist treu.") == "Dios es fiel."
    assert T.clean_llm_output("x" * 200, "Kurz.") == ""          # se puso a explicar: no vale


def test_ollama_y_nllb_de_respaldo():
    fake = _FakeOllama(fail={"en"})
    llm = T.OllamaTranslator(post=fake.post, get=fake.get)
    assert llm.status() == (True, "")
    nllb = T.FakeBackend()
    hib = T.HybridBackend(nllb, llm, ["es", "en"], timeout=1.0)
    svc = T.TranslationService(hib)
    out = svc.translate_sync("Gott ist treu.", "de", ["es", "en", "zh"])
    assert out["es"] == "es: Gott ist treu."               # Ollama
    assert out["zh"] == "[zh] Gott ist treu."              # NLLB (no está en la lista)
    assert out["en"] == "[en] Gott ist treu."              # Ollama falló → NLLB
    assert list(out) == ["es", "en", "zh"]
    assert fake.bodies[0]["options"]["temperature"] == 0 and fake.bodies[0]["stream"] is False
    assert "ollama-translategemma[es,en]" in hib.name


def test_ollama_lento_pasa_a_nllb_y_se_pausa():
    fake = _FakeOllama(delay=0.5)
    hib = T.HybridBackend(T.FakeBackend(), T.OllamaTranslator(post=fake.post, get=fake.get), ["es"], timeout=0.1)
    for _ in range(3):
        assert hib.translate_many("Hallo", "de", ["es"]) == {"es": "[es] Hallo"}
    assert hib.total_failures == 3
    n = len(fake.bodies)
    assert hib.translate_many("Hallo", "de", ["es"]) == {"es": "[es] Hallo"}
    assert len(fake.bodies) == n                           # en pausa: ni siquiera pregunta a Ollama


def test_sin_ollama_queda_nllb():
    nllb = T.FakeBackend()
    assert T.load_hybrid(nllb, "") is nllb                 # sin idiomas: nada cambia
    # Ollama apagado (puerto sin nada escuchando): sigue solo NLLB, sin romper el arranque
    assert T.load_hybrid(nllb, "es", base="http://127.0.0.1:9") is nllb
    assert T.parse_langs("es, EN ,pt-BR,") == ["es", "en", "pt"]


def test_el_traductor_carga_sin_bloquear():
    calls = []

    def load():
        calls.append(1)
        time.sleep(0.2)
        if len(calls) == 1:
            raise TimeoutError(60, "Operation timed out")        # iCloud no entrega un archivo
        return T.FakeBackend()
    svc = T.TranslationService(T.LazyBackend("x", load, pause=0.01))
    assert svc.state == "loading"
    assert asyncio.run(svc.load()) and svc.state == "ready" and len(calls) == 2
    assert svc.translate_sync("Eins.", "de", ["es"]) == {"es": "[es] Eins."}

    def broken():
        raise SystemExit("falta algo")
    svc = T.TranslationService(T.LazyBackend("x", broken))
    assert not asyncio.run(svc.load()) and svc.state == "error" and "falta algo" in svc.error
