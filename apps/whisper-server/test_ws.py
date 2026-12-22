#!/usr/bin/env python3
"""
Prueba de punta a punta del servidor: página → audio → frase → traducción → página.
Usa el Whisper simulado y el traductor simulado: sin modelos, en cualquier ordenador.
Necesita aiohttp (si no está, se salta).
"""
import asyncio
import json
import tempfile

import numpy as np

SR = 16000


def _audio():
    t = np.arange(int(2 * SR)) / SR
    voice = 0.2 * np.sin(2 * np.pi * 200 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))
    rng = np.random.default_rng(1)
    sil = rng.normal(0, 0.0008, SR)
    return (np.concatenate([sil, voice, sil]) * 32767).astype(np.int16)


async def _session(extra_args=(), targets=("es", "en")):
    from aiohttp.test_utils import TestClient, TestServer

    import asr
    import server
    import translate as T

    tmp = tempfile.mkdtemp()
    args = server.build_parser().parse_args(
        ["--engine", "mock", "--translate", "off", "--no-metrics", "--data-dir", tmp + "/td", *extra_args])
    mock = asr.MockTranscriber(context=args.context)
    app = server.build_app(args, transcriber=mock, translator=T.TranslationService(T.FakeBackend()))
    client = TestClient(TestServer(app))
    await client.start_server()
    msgs = []
    try:
        ws = await client.ws_connect("/ws")
        await ws.send_str(json.dumps({"type": "config", "save": False, "src": "de-CH", "targets": list(targets)}))
        pcm = _audio()
        for i in range(0, len(pcm), 1600):                 # como la página: trozos de 0,1 s
            await ws.send_bytes(pcm[i:i + 1600].tobytes())
        await asyncio.sleep(0.6)                           # el trabajador revisa cada 0,15 s
        await ws.send_str(json.dumps({"type": "flush"}))
        while True:
            m = json.loads((await ws.receive(timeout=5)).data)
            msgs.append(m)
            if m["type"] == "flushed":
                break
        await ws.close()
    finally:
        await client.close()
    return msgs, mock


def test_frase_y_traduccion_por_websocket():
    try:
        import aiohttp  # noqa: F401
    except ImportError:
        return "SKIP"
    msgs, _ = asyncio.run(_session())
    ok = next(m for m in msgs if m["type"] == "config_ok")
    assert ok["translate"] == ["es", "en"] and ok["engine"] == "fake" and ok["v"] == 1
    finals = [m for m in msgs if m["type"] == "final"]
    trs = [m for m in msgs if m["type"] == "translation"]
    assert len(finals) == 1 and finals[0]["seq"] == 1 and "Sekunden" in finals[0]["text"], msgs
    assert len(trs) == 1 and trs[0]["seq"] == 1, msgs
    assert trs[0]["tr"] == {"es": "[es] " + finals[0]["text"], "en": "[en] " + finals[0]["text"]}
    assert msgs[-1]["type"] == "flushed"


def test_sin_idiomas_no_traduce():
    try:
        import aiohttp  # noqa: F401
    except ImportError:
        return "SKIP"
    msgs, _ = asyncio.run(_session(targets=()))
    assert not [m for m in msgs if m["type"] == "translation"]
    assert [m for m in msgs if m["type"] == "final"]


async def _sala():
    from aiohttp import WSServerHandshakeError
    from aiohttp.test_utils import TestClient, TestServer

    import asr
    import server
    import translate as T

    tmp = tempfile.mkdtemp()
    args = server.build_parser().parse_args(
        ["--engine", "mock", "--translate", "off", "--no-metrics", "--data-dir", tmp + "/td", "--pin", "4821"])
    app = server.build_app(args, transcriber=asr.MockTranscriber(),
                           translator=T.TranslationService(T.FakeBackend()))
    client = TestClient(TestServer(app))
    await client.start_server()
    out = {}
    try:
        # Una web ajena no puede conectarse a la sala
        try:
            await client.ws_connect("/ws/oyente", headers={"Origin": "https://evil.example"})
            out["evil"] = "conectó"
        except WSServerHandshakeError as exc:
            out["evil"] = exc.status
        # PIN incorrecto
        bad = await client.ws_connect("/ws/oyente")
        await bad.send_str(json.dumps({"type": "hello", "pin": "0000", "device": "movil-malo-01", "lang": "en"}))
        out["bad"] = json.loads((await bad.receive(timeout=5)).data)
        await bad.close()
        # PIN correcto, en inglés
        phone = await client.ws_connect("/ws/oyente")
        await phone.send_str(json.dumps({"type": "hello", "pin": "4821", "device": "movil-bueno-01", "lang": "en"}))
        welcome = json.loads((await phone.receive(timeout=5)).data)
        out["welcome"] = welcome
        # El operador transcribe una frase (y pide español para él)
        op = await client.ws_connect("/ws")
        await op.send_str(json.dumps({"type": "config", "save": False, "src": "de", "targets": ["es"]}))
        pcm = _audio()
        for i in range(0, len(pcm), 1600):
            await op.send_bytes(pcm[i:i + 1600].tobytes())
        await asyncio.sleep(0.6)
        await op.send_str(json.dumps({"type": "flush"}))
        op_msgs = []
        while True:
            m = json.loads((await op.receive(timeout=5)).data)
            op_msgs.append(m)
            if m["type"] == "flushed":
                break
        out["op"] = op_msgs
        phone_msgs = []
        while True:
            m = json.loads((await phone.receive(timeout=5)).data)
            phone_msgs.append(m)
            if m["type"] == "line" and not m.get("pending"):
                break
        out["phone"] = phone_msgs
        await phone.close()
        # Vuelve con su pase (sin PIN) y recibe lo que ya se dijo
        again = await client.ws_connect("/ws/oyente")
        await again.send_str(json.dumps({"type": "hello", "token": welcome["token"], "device": "movil-bueno-01",
                                         "lang": "en", "epoch": welcome["epoch"], "since": 0}))
        out["again"] = [json.loads((await again.receive(timeout=5)).data) for _ in range(2)]
        await again.close()
        await op.close()
        r = await client.get("/api/room")
        out["room"] = await r.json()
    finally:
        await client.close()
    return out


def test_sala_con_moviles():
    try:
        import aiohttp  # noqa: F401
    except ImportError:
        return "SKIP"
    out = asyncio.run(_sala())
    assert out["evil"] == 403, out["evil"]
    assert out["bad"]["type"] == "error" and out["bad"]["code"] == "pin"
    assert out["welcome"]["type"] == "welcome" and out["welcome"]["lang"] == "en" and out["welcome"]["token"]
    final = next(m for m in out["op"] if m["type"] == "final")
    assert any(m["type"] == "translation" and m["tr"] == {"es": "[es] " + final["text"]} for m in out["op"])
    lines = [m for m in out["phone"] if m["type"] == "line"]
    assert lines[0]["pending"] and lines[-1]["text"] == "[en] " + final["text"]
    assert out["again"][0]["type"] == "welcome" and out["again"][1]["text"] == "[en] " + final["text"]
    assert out["room"]["pin"] == "4821" and out["room"]["reachable"] is False   # arrancado solo en local


# ---------------------------------------------------------------------------
# Lo que no puede fallar en directo: cortes, relevos, errores y accesos ajenos
# ---------------------------------------------------------------------------
def _voice(sec):
    t = np.arange(int(sec * SR)) / SR
    return 0.2 * np.sin(2 * np.pi * 200 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))


def _pcm(*parts):
    return (np.concatenate(parts) * 32767).astype(np.int16).tobytes()


SIL = np.random.default_rng(2).normal(0, 0.0008, SR)


class _App:
    """Servidor de pruebas:  async with _App(...) as a:  a.client, a.app"""

    def __init__(self, *extra, transcriber=None, backend=None, tmp=None):
        import asr
        import server
        import translate as T
        self.tmp = tmp or tempfile.mkdtemp()
        args = server.build_parser().parse_args(
            ["--engine", "mock", "--translate", "off", "--no-metrics", "--data-dir", self.tmp + "/td", *extra])
        self.tr = transcriber or asr.MockTranscriber()
        self.app = server.build_app(args, transcriber=self.tr,
                                    translator=T.TranslationService(backend or T.FakeBackend()))

    async def __aenter__(self):
        from aiohttp.test_utils import TestClient, TestServer
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        return self

    async def __aexit__(self, *_):
        await self.client.close()

    async def operator(self, client="pagina-1", **extra):
        ws = await self.client.ws_connect("/ws")
        await ws.send_str(json.dumps({"type": "config", "src": "de", "targets": ["es"], "client": client, **extra}))
        return ws


async def _until(ws, kind, timeout=6):
    seen = []
    while True:
        m = await ws.receive(timeout=timeout)
        assert m.data and isinstance(m.data, str), (kind, m, seen)
        m = json.loads(m.data)
        seen.append(m)
        if m["type"] == kind:
            return m, seen


def _aio(fn):
    """Convierte una prueba asíncrona en una normal (y la salta si falta aiohttp)."""
    def test():
        try:
            import aiohttp  # noqa: F401
        except ImportError:
            return "SKIP"
        return asyncio.run(fn())
    test.__name__ = fn.__name__
    return test


@_aio
async def test_corte_del_operador_no_pierde_nada():
    async with _App() as a:
        op = await a.operator()
        ok, _ = await _until(op, "config_ok")
        phone = await a.client.ws_connect("/ws/oyente")
        await phone.send_str(json.dumps({"type": "hello", "pin": a.app["room"].pin, "device": "movil-bueno-01", "lang": "es"}))
        await _until(phone, "welcome")
        await op.send_bytes(_pcm(SIL, _voice(1.0)))              # media frase…
        await asyncio.sleep(0.2)
        op._response.close()                                    # …y se corta la conexión de golpe
        await asyncio.sleep(0.2)
        op = await a.operator(epoch=ok["epoch"], since=0)
        await op.send_bytes(_pcm(_voice(1.0), SIL))             # el resto, que la página tenía guardado
        final, _ = await _until(op, "final")
        # Una sola frase, entera: 1 s de antes del corte + 1 s de después (y el silencio)
        assert final["seq"] == 1 and float(final["text"].split()[3]) > 2.9, final
        line, seen = await _until(phone, "line")
        assert not any(m.get("state") == "waiting" for m in seen)      # los móviles no notaron nada
        assert a.app["health"].operator_reconnects == 1


@_aio
async def test_frases_que_salieron_sin_la_pagina_se_recuperan():
    async with _App() as a:
        op = await a.operator()
        ok, _ = await _until(op, "config_ok")
        await op.send_bytes(_pcm(SIL, _voice(1.0), SIL))
        await op.close()
        await asyncio.sleep(0.8)
        op = await a.operator(epoch=ok["epoch"], since=0)
        final, _ = await _until(op, "final")
        tr, _ = await _until(op, "translation")
        assert final["seq"] == tr["seq"] == 1 and tr["tr"]["es"].startswith("[es]")


@_aio
async def test_operador_que_no_vuelve():
    async with _App() as a:
        a.app["live"].grace = 0.3
        op = await a.operator()
        await _until(op, "config_ok")
        await op.send_bytes(_pcm(SIL, _voice(1.0)))
        await asyncio.sleep(0.1)
        await op.close()
        await asyncio.sleep(1.0)
        assert a.app["live"].op is None and a.app["room"].operator is None
        assert len(a.app["room"].lines) == 1                    # lo último que se dijo también se publicó


@_aio
async def test_relevo_de_operador():
    async with _App() as a:
        first = await a.operator("pagina-1")
        await _until(first, "config_ok")
        second = await a.operator("pagina-2")
        await _until(second, "operator_busy")
        await second.send_bytes(_pcm(SIL, _voice(1.0), SIL))    # aún no manda: su audio no cuenta
        await asyncio.sleep(0.5)
        assert not a.app["room"].lines
        await second.send_str(json.dumps({"type": "config", "src": "de", "targets": ["es"], "client": "pagina-2",
                                          "takeover": True}))
        await _until(first, "operator_taken")
        await _until(second, "config_ok")
        await second.send_bytes(_pcm(SIL, _voice(1.0), SIL))
        await _until(second, "final")
        await first.send_bytes(_pcm(SIL, _voice(1.0), SIL))
        await asyncio.sleep(0.5)
        assert len(a.app["room"].lines) == 1


@_aio
async def test_whisper_falla_y_se_repite_la_frase():
    import asr

    class Flaky(asr.MockTranscriber):
        def _run(self, audio, final=True, previous=""):
            if self.calls == 0:
                self.calls = 1
                raise RuntimeError("memoria de la GPU")
            return super()._run(audio, final, previous)
    async with _App(transcriber=Flaky()) as a:
        op = await a.operator()
        await op.send_bytes(_pcm(SIL, _voice(1.0), SIL))
        await _until(op, "final")
        assert [w for _, w in a.app["health"].errors] == ["Whisper"]


@_aio
async def test_un_error_inesperado_no_para_la_transcripcion():
    async with _App() as a:
        op = await a.operator()
        await _until(op, "config_ok")
        real, n = a.app["metrics"].whisper_step, [0]

        def boom(*args):
            n[0] += 1
            if n[0] == 1:
                raise OSError("disco lleno")
            return real(*args)
        a.app["metrics"].whisper_step = boom
        await op.send_bytes(_pcm(SIL, _voice(1.0), SIL))
        await asyncio.sleep(1.2)
        await op.send_bytes(_pcm(_voice(1.0), SIL))
        await _until(op, "final")
        assert n[0] == 2


@_aio
async def test_glosario_propio_llega_al_traductor():
    async with _App() as a:
        op = await a.operator(glossary={"de>es": {"Sekunden": "segunditos"}}, builtin=True)
        await op.send_bytes(_pcm(SIL, _voice(1.0), SIL))
        tr, _ = await _until(op, "translation")
        assert "segunditos" in tr["tr"]["es"], tr


@_aio
async def test_webs_ajenas_y_otras_direcciones():
    from aiohttp import WSServerHandshakeError
    async with _App() as a:
        for headers in ({"Origin": "null"}, {"Origin": "https://evil.example"}, {"Host": "evil.example:8765"},
                        {"X-Forwarded-For": "1.2.3.4"}):
            try:
                await a.client.ws_connect("/ws", headers=headers)
                raise AssertionError(f"conectó con {headers}")
            except WSServerHandshakeError as exc:
                assert exc.status == 403
        for path, headers in (("/api/sessions", {"Host": "evil.example"}), ("/oyente", {"Host": "evil.example"}),
                              ("/healthz", {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors"}),
                              ("/healthz", {"CF-Connecting-IP": "1.2.3.4"})):
            assert (await a.client.get(path, headers=headers)).status == 403, (path, headers)
        r = await a.client.post("/api/room/end", headers={"Origin": "https://evil.example"})
        assert r.status == 403
        for path in ("/", "/oyente", "/sala", "/corregir"):
            r = await a.client.get(path)
            csp = r.headers["Content-Security-Policy"]
            assert r.status == 200 and "frame-ancestors 'none'" in csp and "'sha256-" in csp
            assert "script-src 'self' blob: 'unsafe-inline'" not in csp and r.headers["X-Content-Type-Options"] == "nosniff"


@_aio
async def test_healthz_y_comprobacion_sin_texto_de_la_predica():
    async with _App() as a:
        op = await a.operator()
        await op.send_bytes(_pcm(SIL, _voice(1.0), SIL))
        await _until(op, "translation")
        r = await (await a.client.get("/healthz")).json()
        assert r["live"] and r["src"] == "de" and r["whisper"]["state"] == "ready" and "Satz" not in json.dumps(r)
        checks = (await (await a.client.get("/api/comprobar")).json())["checks"]
        levels = {c["id"]: c["level"] for c in checks}
        assert levels["whisper"] == levels["translation"] == "ok" and levels["room"] == "warn", checks


@_aio
async def test_terminar_evento_y_borrar_sesion():
    async with _App() as a:
        op = await a.operator(save=True)
        await op.send_bytes(_pcm(SIL, _voice(1.0), SIL))
        saved, _ = await _until(op, "saved")
        assert (await a.client.post("/api/room/end")).status == 409          # sigue en marcha
        assert (await a.client.post(f"/api/sessions/{saved['session']}/delete", json={})).status == 400
        await op.send_str(json.dumps({"type": "flush"}))
        await _until(op, "flushed")
        r = await a.client.post("/api/room/end")
        assert r.status == 200 and not a.app["room"].lines
        assert (await a.client.post(f"/api/sessions/{saved['session']}/delete", json={})).status == 200
        assert await (await a.client.get("/api/sessions")).json() == []


@_aio
async def test_cerrar_con_moviles_conectados_es_rapido():
    import time
    a = _App()
    async with a:
        phones = []
        for i in range(20):
            ws = await a.client.session.ws_connect(a.client.make_url("/ws/oyente"), autoclose=False)
            await ws.send_str(json.dumps({"type": "hello", "pin": a.app["room"].pin, "device": f"movil-dormido-{i:02d}", "lang": "es"}))
            phones.append(ws)                                    # y no vuelve a leer: pantalla apagada
        await asyncio.sleep(0.3)
        assert len(a.app["room"].listeners) == 20
        t0 = time.monotonic()
        await a.app.shutdown()
        took = time.monotonic() - t0
    assert took < 3, took


@_aio
async def test_unir_frases_es_opcional():
    import asr

    class Pieces(asr.MockTranscriber):
        texts = ["Und Jesus sprach", "zu ihnen: Folgt mir.", "Amen"]

        def _run(self, audio, final=True, previous=""):
            self.calls += 1
            return self.texts[min(self.calls, 3) - 1]
    async with _App("--unir-frases", "2", transcriber=Pieces()) as a:
        op = await a.operator()
        for _ in range(3):
            await op.send_bytes(_pcm(SIL, _voice(1.0), SIL))
            await asyncio.sleep(0.5)
        first, _ = await _until(op, "final")
        second, _ = await _until(op, "final")
        assert first["text"] == "Und Jesus sprach zu ihnen: Folgt mir." and second["text"] == "Amen"


@_aio
async def test_la_sala_sobrevive_a_un_reinicio():
    tmp = tempfile.mkdtemp()
    async with _App(tmp=tmp) as a:
        op = await a.operator()
        await op.send_bytes(_pcm(SIL, _voice(1.0), SIL))
        await _until(op, "translation")
        pin, epoch = a.app["room"].pin, a.app["room"].epoch
    async with _App(tmp=tmp) as b:
        room = b.app["room"]
        assert (room.pin, room.epoch, len(room.lines)) == (pin, epoch, 1)
    async with _App("--no-recordar-sala", tmp=tmp) as c:
        assert not c.app["room"].lines
    import os
    assert not os.path.exists(tmp + "/.sala-actual.json")


@_aio
async def test_whisper_colgado_en_directo_no_pierde_la_frase():
    """De punta a punta: Whisper se cuelga con la primera frase; se reinicia solo y salen las dos, en orden."""
    from asr_process import ProcessTranscriber
    from test_process import _Flaky
    tr = ProcessTranscriber(tempfile.mkdtemp() + "/usado", "hang", factory=_Flaky, timeout=0.7)
    async with _App(transcriber=tr) as a:
        await tr.ready()
        op = await a.operator()
        await op.send_bytes(_pcm(SIL, _voice(1.0), SIL))
        await asyncio.sleep(0.4)
        await op.send_bytes(_pcm(_voice(3.0), SIL))
        first, _ = await _until(op, "final", timeout=15)
        second, _ = await _until(op, "final", timeout=15)
        assert (first["seq"], second["seq"]) == (1, 2) and tr.restarts == 1
        assert [float(m["text"].split()[3]) for m in (first, second)] == [3.0, 4.0], (first, second)   # todo el audio


@_aio
async def test_lo_dicho_mientras_carga_el_traductor_se_traduce_despues():
    import threading

    import translate as T
    go = threading.Event()
    lazy = T.LazyBackend("lento", lambda: (go.wait(10), T.FakeBackend())[1])
    async with _App(backend=lazy) as a:
        op = await a.operator()                                  # la página ya funciona
        await op.send_bytes(_pcm(SIL, _voice(1.0), SIL))
        first, _ = await _until(op, "translation")
        report = await (await a.client.get("/healthz")).json()
        assert first.get("error") and report["translation"]["state"] == "loading" and report["errors_5min"] == 0
        assert "Cargando el traductor" in json.dumps(report, ensure_ascii=False)
        go.set()
        late, _ = await _until(op, "translation")
        assert late["seq"] == 1 and late["tr"]["es"].startswith("[es]")
