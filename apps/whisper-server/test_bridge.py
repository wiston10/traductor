#!/usr/bin/env python3
"""Pruebas del puente con el hosting (sin red: el hosting se simula)."""
import asyncio

import bridge as B
import rooms as R
import translate as T


class _FakeHost:
    def __init__(self, langs=None, fail=0):
        self.bodies, self.langs, self.fail = [], langs or {}, fail

    async def post(self, url, body, key):
        assert url.endswith("api.php?a=push") and key == "k" * 24
        if self.fail:
            self.fail -= 1
            raise ConnectionError("sin internet")
        self.bodies.append(body)
        return {"ok": True, "langs": self.langs, "listeners": sum(self.langs.values())}


def test_clave():
    import tempfile
    from pathlib import Path
    p = Path(tempfile.mkdtemp()) / ".clave-puente"
    p.write_text("x" * 30 + "\n")
    assert B.load_key("", p) == "x" * 30
    assert B.load_key("y" * 24, p) == "y" * 24
    try:
        B.load_key("corta", Path("/no/existe"))
        raise AssertionError("debía fallar")
    except SystemExit:
        pass


def test_frases_y_traducciones_llegan_al_hosting():
    async def run():
        fake = T.FakeBackend()
        room = R.Room("de", pin="4821", translator=T.TranslationService(fake))
        host = _FakeHost(langs={"es": 2, "en": 1})
        br = B.Bridge("https://web.ch/traductor/api.php", "k" * 24, room, post=host.post)
        room.bridge = br
        assert br.base == "https://web.ch/traductor"
        room.start()
        await br.send_once()                                  # primera señal: idiomas de los móviles
        assert room.active_langs() == ["es", "en"]
        assert room.stats()["listeners"] == 3
        await room.set_operator(lambda m: asyncio.sleep(0), [])
        seq = await room.publish_final("Gott ist treu.")
        await room.wait_translations()
        await br.send_once()
        sent = {ln["seq"]: ln for b in host.bodies for ln in b["lines"]}
        assert sent[seq]["text"] == "Gott ist treu."
        assert sent[seq]["tr"] == {"es": "[es] Gott ist treu.", "en": "[en] Gott ist treu."}
        last = host.bodies[-1]
        assert last["pin"] == "4821" and last["live"] is True and last["src"] == "de"
        assert last["epoch"] == room.epoch
        # Un móvil del hosting elige un idioma nuevo: se traducen también las frases recientes
        host.langs = {"es": 2, "en": 1, "fr": 1}
        await br.send_once()
        await room.wait_translations()
        assert "fr" in room.lines[-1].tr
        await room.stop()
    asyncio.run(run())


def test_sin_traducir_y_terminar_evento_llegan_al_hosting():
    async def run():
        room = R.Room("de", pin="4821")                       # sin traductor
        host = _FakeHost(langs={"es": 1})
        br = B.Bridge("https://web.ch/api.php", "k" * 24, room, post=host.post)
        room.bridge = br
        await room.publish_final("Erste.")
        await br.send_once()
        assert host.bodies[-1]["lines"][0]["fail"] == ["*"] and "end" not in host.bodies[-1]
        old = room.epoch
        host.fail = 1
        await room.end_event()
        assert await br.send_once() is False                  # sin internet: se vuelve a intentar
        assert await br.send_once() is True
        assert host.bodies[-1]["end"] is True and host.bodies[-1]["epoch"] != old and not host.bodies[-1]["lines"]
        await br.send_once()
        assert "end" not in host.bodies[-1]
    asyncio.run(run())


def test_sin_internet_no_se_pierde_nada():
    async def run():
        room = R.Room("de", pin="1")
        host = _FakeHost(fail=2)
        br = B.Bridge("https://web.ch/api.php", "k" * 24, room, post=host.post)
        room.bridge = br
        await room.publish_final("Erste.")
        assert await br.send_once() is False and await br.send_once() is False
        await room.publish_final("Zweite.")
        assert await br.send_once() is True
        assert [ln["text"] for ln in host.bodies[0]["lines"]] == ["Erste.", "Zweite."]
        assert br.dirty == set()
    asyncio.run(run())
