#!/usr/bin/env python3
"""Pruebas de las voces naturales (Azure simulado: sin internet y sin gastar nada)."""
import asyncio
import json
import tempfile
from pathlib import Path


def _cloud(status=200, delay=0.0, limit=1000, folder=None):
    import cloud_voice as C
    calls = []

    async def post(voice, ssml):
        calls.append((voice, ssml))
        await asyncio.sleep(delay)
        return status, b"mp3-" + voice.encode()
    return C.CloudVoice(post, Path(folder or tempfile.mkdtemp()) / ".voz-gasto.json", limit), calls


def test_un_audio_por_frase_y_voz_para_todos():
    async def go():
        c, calls = _cloud(delay=0.02)
        got = []
        assert c.request(1, "es", "v", "Fe & paz <3", got.append) == "wait"
        assert c.request(1, "es", "v", "Fe & paz <3", got.append) == "wait"
        await asyncio.sleep(0.08)
        assert len(calls) == 1 and got[0] == got[1] and c.audio[got[0]].startswith(b"mp3")
        assert "Fe &amp; paz &lt;3" in calls[0][1]
        assert c.request(1, "es", "v", "", got.append) == got[0]          # ya existe: sin pedirlo otra vez
        assert c.request(2, "es", "v", "vieja", got.append, start=False) == ""     # lo antiguo no gasta
        c.clear()
        assert not c.audio
    asyncio.run(go())


def test_cupo_del_mes_y_clave_rechazada():
    import cloud_voice as C
    assert C.cost("abc") == 3 and C.cost("神愛") == 4

    async def go():
        folder = tempfile.mkdtemp()
        c, calls = _cloud(limit=10, folder=folder)
        changed = []
        c.on_change = lambda: changed.append(1)
        c.request(1, "es", "v", "12345678", lambda _i: None)
        await asyncio.sleep(0.02)
        again, _ = _cloud(limit=10, folder=folder)
        assert again.used == 8                                            # se recuerda tras un reinicio
        assert c.request(2, "es", "v", "12345", lambda _i: None) == "" and c.voices("es") == [] and changed
        bad, _ = _cloud(status=401)
        got = []
        bad.request(1, "es", "v", "hola", got.append)
        await asyncio.sleep(0.02)
        assert got == [""] and bad.off and bad.used == 0
        slow, calls = _cloud(status=500)
        for i in range(5):
            slow.request(i, "es", "v", "hola", lambda _i: None)
            await asyncio.sleep(0.01)
        assert len(calls) == 3 and not slow.off                           # tres fallos: descansa
    asyncio.run(go())


def test_como_mucho_tres_voces_a_la_vez():
    from cloud_voice import active_voices
    got = active_voices([("es", "a")] * 3 + [("es", "b")] * 2 + [("fr", "c")] * 2 + [("es", "d"), ("it", "e")])
    assert got == {("es", "a"): "a", ("es", "b"): "b", ("fr", "c"): "c", ("es", "d"): "a", ("it", "e"): ""}


def test_lista_completa_de_voces():
    import cloud_voice as C

    def v(name, **k):
        loc = "-".join(name.split("-")[:2])
        return {"ShortName": name, "LocalName": name.split("-")[2], "Locale": loc, "VoiceType": "Neural", "Status": "GA", **k}
    raw = [v("es-AR-ElenaNeural"), v("es-ES-AlvaroNeural"), v("es-ES-ElviraNeural"), v("es-ES-X:DragonHDLatestNeural"),
           v("es-MX-HdNeural", VoiceType="NeuralHD"), v("es-MX-ViejaNeural", Status="Deprecated"), v("zh-HK-HiuNeural"),
           v("zh-CN-XiaoxiaoNeural"), v("sv-SE-SofieNeural")]
    got = C.catalog(raw)
    assert [x[0] for x in got["es"]] == ["es-ES-ElviraNeural", "es-ES-AlvaroNeural", "es-AR-ElenaNeural"]
    assert [x[0] for x in got["zh"]] == ["zh-CN-XiaoxiaoNeural"] and "sv" not in got

    async def go():
        c, _ = _cloud()
        await c.load_voices()                                             # Azure no contesta: quedan las principales
        assert c.valid("es", "es-CO-SalomeNeural") and not c.valid("fr", "es-CO-SalomeNeural")
    asyncio.run(go())


def test_cada_movil_oye_la_voz_que_elige():
    try:
        import aiohttp  # noqa: F401
    except ImportError:
        return "SKIP"
    from test_ws import SIL, _App, _pcm, _until, _voice

    async def go():
        async with _App() as a:
            c, calls = _cloud()
            room = a.app["room"]
            room.set_cloud(c)
            phones = []
            for i, voice in enumerate(("es-ES-ElviraNeural", "es-MX-JorgeMultilingualNeural", "", "inventada")):
                p = await a.client.ws_connect("/ws/oyente")
                await p.send_str(json.dumps({"type": "hello", "pin": room.pin, "device": f"movil-voz-{i}", "lang": "es"}))
                v, _ = await _until(p, "voices")
                assert ["es-ES-ElviraNeural", "Elvira", "ES"] in v["voices"]
                if voice:
                    await p.send_str(json.dumps({"type": "listen", "on": True, "voice": voice}))
                phones.append(p)
            await asyncio.sleep(0.05)
            op = await a.operator()
            await op.send_bytes(_pcm(SIL, _voice(1.0), SIL))
            ids = []
            for p in phones[:2]:
                m, _ = await _until(p, "audio")
                r = await a.client.get("/voz/" + m["voice"])
                assert r.status == 200 and r.content_type == "audio/mpeg"
                ids.append(await r.read())
            assert ids == [b"mp3-es-ES-ElviraNeural", b"mp3-es-MX-JorgeMultilingualNeural"] and len(calls) == 2
            assert all("[es]" in ssml for _v, ssml in calls)              # va la traducción, no el original
            assert (await a.client.get("/voz/otra-cosa")).status == 404
            stats = await (await a.client.get("/api/room")).json()
            assert stats["voice"]["used"] > 0
            await op.close()
    asyncio.run(go())


def test_el_mac_ofrece_la_app_de_android():
    try:
        import aiohttp  # noqa: F401
    except ImportError:
        return "SKIP"
    from test_ws import _App

    async def go():
        async with _App() as a:
            a.app["apk"] = Path(a.tmp) / "traductor.apk"
            assert (await a.client.get("/traductor.apk")).status == 404
            assert not (await (await a.client.get("/api/room")).json())["apk"]
            a.app["apk"].write_bytes(b"PK")
            r = await a.client.get("/traductor.apk")
            assert r.status == 200 and "android.package-archive" in r.headers["Content-Type"] and await r.read() == b"PK"
    asyncio.run(go())
