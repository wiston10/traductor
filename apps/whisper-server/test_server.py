#!/usr/bin/env python3
"""Pruebas rápidas (sin modelos ni aiohttp). Uso: python3 run_tests.py  (o este archivo solo)"""
import numpy as np

import asr
import net
import segmenter

# Nombres de siempre, ahora repartidos en módulos
class s:  # noqa: N801
    Segmenter = segmenter.Segmenter
    origin_allowed = staticmethod(net.origin_allowed)
    strip_prompt = staticmethod(asr.strip_prompt)
    echoes_prompt = staticmethod(asr.echoes_prompt)
    looks_broken = staticmethod(asr.looks_broken)
    resolve_mlx_model = staticmethod(asr.resolve_mlx_model)
    MLX_SWISS_PATH = asr.MLX_SWISS_PATH
    DEFAULT_MODEL = asr.DEFAULT_MODEL

SR = 16000
rng = np.random.default_rng(0)


def voice(sec, amp=0.2):
    t = np.arange(int(sec * SR)) / SR
    return (amp * np.sin(2 * np.pi * 200 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))).astype(np.float32)


def sil(sec):
    return rng.normal(0, 0.0008, int(sec * SR)).astype(np.float32)


def run(audio):
    seg = s.Segmenter(1.0, 0.5, 6.0)
    now, finals = 0.0, []
    for i in range(0, len(audio), 1600):
        seg.add((audio[i:i + 1600] * 32767).astype(np.int16).tobytes())
        now += 0.1
        kind, a = seg.decide(now)
        if kind == "final":
            finals.append(len(a) / SR)
    return finals, seg


def test_frases_con_pausa():
    finals, _ = run(np.concatenate([sil(1), voice(2), sil(1), voice(3), sil(1)]))
    assert len(finals) == 2, finals


def test_tos_se_descarta():
    finals, _ = run(np.concatenate([sil(1), voice(0.12), sil(1), voice(2), sil(1)]))
    assert len(finals) == 1, finals


def test_voz_floja_se_detecta():
    finals, _ = run(np.concatenate([sil(1), voice(2, amp=0.012), sil(1)]))
    assert len(finals) == 1, finals


def test_sin_pausas_corta_a_tiempo():
    finals, _ = run(np.concatenate([sil(1), voice(20)]))
    assert len(finals) >= 2 and all(f <= 6.01 for f in finals), finals


def test_sin_texto_provisional():
    seg = s.Segmenter(0, 0.5, 6.0)                 # --partial-every 0
    audio = np.concatenate([sil(0.5), voice(3), sil(1)])
    kinds = []
    now = 0.0
    for i in range(0, len(audio), 1600):
        seg.add((audio[i:i + 1600] * 32767).astype(np.int16).tobytes())
        now += 0.1
        k, _ = seg.decide(now)
        if k:
            kinds.append(k)
    assert kinds == ["final"], kinds


def test_no_provisional_si_la_frase_acaba():
    seg = s.Segmenter(1.0, 0.5, 6.0)
    seg.add((np.concatenate([sil(0.3), voice(2), sil(0.3)]) * 32767).astype(np.int16).tobytes())
    k, _ = seg.decide(10.0)                        # 0,3 s de pausa al final: la frase está acabando
    assert k is None, k


def _feed(seg, audio):
    seg.add((audio * 32767).astype(np.int16).tobytes())


def test_atraso_se_corta_en_las_pausas():
    """Whisper estuvo 35 s parado: antes salía un solo trozo de 36 s; ahora, frases de tamaño normal."""
    seg = s.Segmenter(0, 0.5, 6.0)
    _feed(seg, np.concatenate([x for _ in range(9) for x in (voice(3.2), sil(0.8))]))    # 36 s
    parts = []
    for _ in range(40):
        kind, audio = seg.decide(0)
        if kind == "final":
            parts.append(len(audio) / SR)
    assert sum(parts) > 35 and max(parts) <= 12.6 and len(parts) >= 3, parts
    # Sin ninguna pausa también hay tope
    seg = s.Segmenter(0, 0.5, 6.0)
    _feed(seg, voice(36))
    parts = [len(a) / SR for a in (seg.decide(0)[1] for _ in range(40)) if a is not None]
    assert max(parts) <= 12.6 and sum(parts) > 30, parts


def test_dos_frases_seguidas_no_se_pegan():
    """Mientras Whisper trabajaba se dijeron dos frases: sale primero la primera."""
    seg = s.Segmenter(0, 0.5, 6.0)
    _feed(seg, np.concatenate([voice(2), sil(0.7), voice(2), sil(0.7)]))
    first, second = seg.decide(0)[1], seg.decide(0)[1]
    assert 2.3 < len(first) / SR < 2.8 and 2.3 < len(second) / SR < 3.2, (len(first), len(second))


def test_parar_con_mucho_pendiente():
    seg = s.Segmenter(0, 0.5, 6.0)
    _feed(seg, voice(30))
    parts = [len(a) / SR for a in seg.flush_parts()]
    assert abs(sum(parts) - 30) < 0.1 and max(parts) <= 12.6 and seg.seconds == 0, parts


def test_audio_en_espera_tiene_limite():
    seg = s.Segmenter(0, 0.5, 6.0)
    for _ in range(32):
        _feed(seg, sil(10))
    assert seg.seconds == segmenter.MAX_BUFFER_S and 19.9 < seg.lost_s < 20.1


def test_flush():
    _, seg = run(np.concatenate([sil(0.5), voice(2.0)]))
    assert seg.flush() is not None and seg.seconds == 0
    _, seg = run(sil(1.0))
    assert seg.flush() is None


def test_origenes():
    assert s.origin_allowed(None, [])
    # «null» lo manda también cualquier web ajena desde un marco aislado: solo si se pide
    assert not s.origin_allowed("null", []) and s.origin_allowed("null", ["null"])
    assert s.origin_allowed("http://localhost:8765", [])
    assert not s.origin_allowed("https://evil.example", [])
    assert not s.origin_allowed("http://localhost.evil.example", [])
    assert s.origin_allowed("https://x.github.io", ["https://x.github.io"])


def test_vocabulario():
    vocab = "Predigt im Gottesdienst. Jesus Christus, Heiliger Geist, Johannes, Petrus, Paulus."
    # Si transformers devuelve el vocabulario delante, se quita
    assert s.strip_prompt(vocab + " Heute lesen wir Johannes.", vocab) == "Heute lesen wir Johannes."
    assert s.strip_prompt("Heute lesen wir.", vocab) == "Heute lesen wir."
    # Whisper "leyendo" la lista en el silencio: se descarta
    assert s.echoes_prompt("Johannes, Petrus, Paulus.", vocab)
    # Una frase normal que menciona nombres de la lista: NO se descarta
    assert not s.echoes_prompt("Heute lesen wir, was Petrus und Johannes sagten.", vocab)
    assert not s.echoes_prompt("Johannes und Petrus", "")


def test_almacen_entrenamiento():
    import tempfile
    from pathlib import Path
    import training_store as ts
    root = Path(tempfile.mkdtemp()) / "training-data"
    rec = ts.Recorder(root)
    rec.save(voice(2), "Heute lesen wir Johannes.")
    rec.save(voice(1), "Musik")
    sid = rec.dir.name
    ts.update_segment(root, sid, "000001", "Heute lesen wir im Johannesevangelium.", "corrected")
    ts.update_segment(root, sid, "000002", None, "discarded")
    info = ts.get_session(root, sid)
    assert info["done"] == 1 and info["discarded"] == 1 and info["pending"] == 0
    assert info["items"][0]["auto_text"] == "Heute lesen wir Johannes."     # se conserva el original
    for bad_sid, bad_seg in (("../etc", "000001"), (sid, "../x")):
        try:
            ts.update_segment(root, bad_sid, bad_seg, "x", "ok")
            raise AssertionError("debería rechazar rutas peligrosas")
        except (ValueError, FileNotFoundError):
            pass
    assert ts.word_errors("Heute lesen wir im Evangelium.", "heute lesen wir in evangelium") == (1, 5)
    assert ts.word_errors("Er heißt Paulus", "er heisst paulus") == (0, 3)


def test_modo_idea():
    import idea
    m = idea.build_messages(["a", "b", "c", "d", "e"], "Gott liebt die Welt.", "de", "es", input_mode="ambos")
    assert "alemán" in m[0]["content"] and "español" in m[0]["content"]
    assert m[-1]["content"].count("\n- ") == 4                      # solo 4 frases de contexto
    assert len(m) == 10                                               # sistema + 4 ejemplos + pregunta
    lit = idea.build_messages(["Gott liebt uns."], "Darum gab er seinen Sohn.", "de", "es",
                              "Por eso dio a su Hijo.", input_mode="literal", context_literal=["Dios nos ama."])
    assert all("Darum" not in x["content"] and "Wir lesen" not in x["content"] for x in lit)   # sin alemán
    assert "- Dios nos ama." in lit[-1]["content"]
    m2 = idea.build_messages([], "x", "de", "es", literal="Por eso dio a su Hijo.", input_mode="ambos")
    assert "Traducción literal:\nPor eso dio a su Hijo." in m2[-1]["content"]
    assert idea.clean_output("...") == "" and idea.clean_output("…") == ""
    assert idea.clean_output("<think>x</think>\nDios ama al mundo.") == "Dios ama al mundo."
    assert idea.clean_output("**Frase: Oremos juntos.**") == "Oremos juntos."
    assert idea.clean_output("Idea principal: «La gracia nos salva.»\nPorque…") == "La gracia nos salva."
    # Modelos que "razonan en voz alta" (caso real con qwen3:4b): nunca se muestran como idea
    assert idea.clean_output("Okay, let's tackle this translation request. So, the user wants") == ""
    assert idea.clean_output("The user wants...\n</think>\n\nDios ama al mundo.") == "Dios ama al mundo."


def test_metricas_y_pausa():
    import tempfile
    from pathlib import Path
    import metrics as M
    m = M.Metrics(Path(tempfile.mkdtemp()) / "metrics")
    for _ in range(5):
        m.whisper_step("partial", 4, 0.8)
    assert not m.whisper_overloaded(2.0)                 # va bien: ideas permitidas
    for _ in range(6):
        m.whisper_step("partial", 6, 3.2)
    assert m.whisper_overloaded(2.0)                     # va lento: ideas en pausa
    m.whisper_cost_at -= 25
    assert not m.whisper_overloaded(2.0)                 # silencio: se reanuda
    m.log("idea", ms=4000, result="ok")
    lines = m.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 12 and '"ev": "idea"' in lines[-1]


def test_metricas_nunca_lanzan_errores():
    import tempfile
    from pathlib import Path
    import metrics as M
    m = M.Metrics(Path(tempfile.mkdtemp()) / "metrics")
    m.path = Path("/no/existe/x.jsonl")                  # disco desmontado o lleno
    m.whisper_step("final", 4, 0.8)
    m.log("raro", valor={1, 2})                          # algo que no se puede escribir en JSON
    assert m.failed and m.whisper_cost > 0
    f = Path(tempfile.mkdtemp()) / "ocupado"
    f.write_text("")
    assert M.Metrics(f / "metrics").path is None         # ni al arrancar


def test_borrar_y_caducar_sesiones():
    import tempfile
    from datetime import datetime
    from pathlib import Path
    import training_store as ts
    root = Path(tempfile.mkdtemp())
    rec = ts.Recorder(root)
    rec.save(voice(1), "Eins")
    sid = rec.dir.name
    old = root / "2026-01-02_100000"
    old.mkdir()
    (root / "otra-cosa").mkdir()
    now = datetime(2026, 3, 1)
    assert ts.expired_sessions(root, 0, now) == []                        # por defecto no caduca nada
    assert ts.expired_sessions(root, 30, now) == ["2026-01-02_100000"]
    for bad in ("../x", "2026-13", "otra-cosa"):
        try:
            ts.delete_session(root, bad)
            raise AssertionError("debía rechazarlo")
        except ValueError:
            pass
    assert ts.delete_session(root, sid) == 1
    assert sorted(p.name for p in root.iterdir()) == ["2026-01-02_100000", "otra-cosa"]


def test_direccion_del_servidor():
    ok = net.host_allowed
    assert ok("localhost:8765") and ok("127.0.0.1:8765") and ok("[::1]:8765") and ok("192.168.1.5:8765")
    assert not ok("evil.example:8765") and not ok("") and not ok("localhost.evil.example")
    assert ok("sala.iglesia.ch", {"sala.iglesia.ch"})
    # Detrás de un túnel, cada móvil cuenta por separado; en la red local no se cree lo que diga la cabecera
    assert net.client_address("127.0.0.1", {"X-Forwarded-For": "1.1.1.1, 2.2.2.2"}) == "2.2.2.2"
    assert net.client_address("192.168.1.9", {"X-Forwarded-For": "1.1.1.1"}) == "192.168.1.9"


def test_semaforo():
    import health as H
    now = [1000.0]
    slow = H.Health(clock=lambda: now[0], wait=5.0, longer=4.0)      # la espera elegida no es una avería
    slow.delivered(17.0), slow.translated(7.0)
    assert slow.report()["level"] == "ok"
    slow.delivered(30.0)
    assert slow.report()["level"] == "alert"
    h = H.Health(clock=lambda: now[0])
    assert h.report()["text"] == "Todo bien" and h.report()["level"] == "ok"
    for _ in range(10):
        h.whisper_step(2.0)
        h.delivered(13.0)
    r = h.report()
    assert r["level"] == "warn" and r["text"] == "Con retraso de 13 s", r
    h.whisper_since = now[0] - 9
    assert "no responde" in h.report()["text"] and h.report()["level"] == "alert"
    h.whisper_since = None
    now[0] += 200                                            # los tiempos viejos ya no dicen nada
    assert h.report()["level"] == "ok"
    h.voice(True)
    now[0] += 13
    assert h.report(active=True)["items"][0]["id"] == "silent" and h.report(active=False)["level"] == "ok"
    h.phrase(dropped=False)
    for _ in range(3):
        h.error("Whisper")
    assert h.report()["level"] == "alert"
    now[0] += 301
    assert h.report()["level"] == "ok"
    from types import SimpleNamespace
    slow = SimpleNamespace(state="loading", loading_since=now[0] - 30)
    assert h.report(transcriber=slow)["text"] == "Cargando Whisper…"
    slow.loading_since = now[0] - 300
    assert "5 min cargando" in h.report(transcriber=slow)["text"]
    h.memory_gb = 0.5
    assert h.report()["items"][0] == {"id": "memory", "level": "alert",
                                      "text": "Queda poca memoria (0.5 GB): cierra otros programas"}


def test_memoria_y_temperatura_del_mac():
    import health as H
    txt = ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free:   100000.\n"
           "Pages active: 5.\nPages inactive:  50000.\nPages speculative: 1000.\nPages purgeable: 0.\n")
    assert H.parse_vm_stat(txt) == round(151000 * 16384 / 1e9, 2)
    assert H.parse_vm_stat("") is None
    assert "80 %" in H.parse_thermal("CPU_Speed_Limit \t= 80\n") and H.parse_thermal("CPU_Speed_Limit = 100") == ""


def test_modelos_descargados():
    import os
    import tempfile
    from pathlib import Path
    import model_versions as V
    before = {k: os.environ.get(k) for k in ("HF_HUB_CACHE", "HF_HUB_OFFLINE")}
    try:
        cache = Path(tempfile.mkdtemp())
        os.environ["HF_HUB_CACHE"] = str(cache)
        os.environ.pop("HF_HUB_OFFLINE", None)
        name = "facebook/nllb-200-distilled-600M"
        assert V.cached_revision(name) == (False, None) and V.revision_for(name) == V.REVISIONS[name]
        snap = cache / "models--facebook--nllb-200-distilled-600M" / "snapshots" / "abc"
        snap.mkdir(parents=True)
        (snap / "config.json").write_text("{}")
        (snap.parents[1] / "refs").mkdir()
        (snap.parents[1] / "refs" / "main").write_text("abc")
        assert V.cached_revision(name) == (False, None)              # faltan los pesos: descarga a medias
        assert V.cached_revision(name, weights=False) == (True, None)
        (snap / "model.safetensors").write_text("x")
        assert V.revision_for(name) is None                          # se usa la que hay, sin bajar otra
        seen = []

        def load():
            seen.append(os.environ.get("HF_HUB_OFFLINE"))
            if len(seen) == 1:
                raise OSError("falta un archivo")
            return "cargado"
        assert V.load_with_cache(name, load) == "cargado"
        assert seen == ["1", None] and "HF_HUB_OFFLINE" not in os.environ      # si falta algo, con internet
    finally:
        for k, v in before.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def test_motor_mlx_eleccion_de_modelo():
    assert s.resolve_mlx_model("turbo") == "mlx-community/whisper-large-v3-turbo"
    assert s.resolve_mlx_model("mlx-community/otro") == "mlx-community/otro"
    if not (s.MLX_SWISS_PATH / "config.json").exists():
        try:
            s.resolve_mlx_model(s.DEFAULT_MODEL)
            raise AssertionError("debía pedir la conversión")
        except SystemExit as exc:
            assert "convert_to_mlx.sh" in str(exc)


def test_detector_de_bucles():
    # Casos reales del contexto corto (bench del 23.11.2026)
    assert s.looks_broken("Liebe und Besonnenheit. Und ich hörte... ... und ich hörte... ... und ich hörte...")
    assert s.looks_broken("Ein Jesus kann ein Jesus auf der Pischung ein Säge ein Säge ein Säge")
    assert s.looks_broken("Ich bitte dich. Du hast siebe. Du hast siebe. Du hast siebe. Du hast siebe.")
    assert s.looks_broken("Hallo", n_tokens=40, max_tokens=40)          # agotó el límite
    # Frases buenas: no se repiten
    assert not s.looks_broken("Denn der Geist, den Gott uns gegeben hat, macht uns nicht.")
    assert not s.looks_broken("Ich lasse vor, darum bitte ich dich, lass Gottes Gabe voll in dir wirksam werden.")
    assert not s.looks_broken("")


def test_puerta_de_volumen():
    # Por defecto (-50 dB) la voz floja de una pestaña con poco volumen PASA
    seg = s.Segmenter(0, 0.5, 6.0, gate_db=-50)
    finals = []
    audio = np.concatenate([sil(1), voice(2, amp=0.012), sil(1)])
    for i in range(0, len(audio), 1600):
        seg.add((audio[i:i + 1600] * 32767).astype(np.int16).tobytes())
        k, a = seg.decide(i / SR)
        if k == "final":
            finals.append(a)
    assert len(finals) == 1 and seg.gated == 0
    # Con una puerta más alta, esa misma frase NO se manda al modelo
    seg = s.Segmenter(0, 0.5, 6.0, gate_db=-30)
    for i in range(0, len(audio), 1600):
        seg.add((audio[i:i + 1600] * 32767).astype(np.int16).tobytes())
        k, _ = seg.decide(i / SR)
        assert k is None
    assert seg.gated == 1
    assert segmenter.level_db(voice(1, amp=0.2)) > -20 > segmenter.level_db(voice(1, amp=0.01))


def test_lista_de_palabras_se_descarta():
    # Fallo documentado por Barnaba: Whisper «lee» el glosario como lista
    assert asr.looks_like_list("Grossrat, Grossrätin, Schäupte, Schöttemberg, Schubstabe, Schutze")
    assert asr.looks_like_list("Matthäus, Markus, Lukas, Johannes, Apostelgeschichte.")
    assert not asr.looks_like_list("Matthäus, Markus und Lukas erzählen, was Jesus tat.")
    assert not asr.looks_like_list("Ja, ich bin sicher, Jesus ist dir begegnet.")
    vocab = "Predigt im Gottesdienst, Barmherzigkeit, Heiliger Geist"
    assert asr.should_drop("Matthäus, Markus, Lukas, Johannes, Römer.", vocab)
    # Sin --vocab no hay lista que «leer»: es lo que se dijo (Gálatas 5:22)
    fruto = "Liebe, Freude, Friede, Geduld, Freundlichkeit, Güte, Treue, Sanftmut."
    assert not asr.should_drop(fruto) and asr.drop_reason("Danke fürs Zuschauen!") == "alucinación"


def test_contexto_frase_anterior():
    largo = "Und Jesus sprach zu ihnen: " + "Folgt mir nach, " * 20 + "und ich mache euch zu Menschenfischern."
    tail = asr.context_tail(largo)
    assert len(tail) <= asr.CONTEXT_CHARS and tail.endswith("Menschenfischern.") and not tail.startswith(" ")
    m = asr.MockTranscriber(context="confirmed")
    assert m.prompt_for("Gott liebt uns.") == "Gott liebt uns."
    assert asr.MockTranscriber().prompt_for("Gott liebt uns.") == ""          # sin --context: nada
    m.prompt_text = "Jesus Christus, Heiliger Geist"
    assert m.prompt_for("Gott liebt uns.") == "Jesus Christus, Heiliger Geist"  # el vocabulario manda


def test_whisper_simulado():
    m = asr.MockTranscriber()
    assert m._run(np.zeros(int(0.1 * SR), dtype=np.float32)) == ""
    assert m._run(np.zeros(2 * SR, dtype=np.float32)) == "Satz 2 mit 2.0 Sekunden."
    assert asr.make_transcriber("mock", "x", None, "de").__class__ is asr.MockTranscriber


def test_dialecto():
    import dialect
    d = dialect.Dialect({"nöd": "nicht", "öppis": "etwas"})
    assert d.apply("Das isch nöd öppis Neues. Nöd jetzt.") == "Das isch nicht etwas Neues. Nicht jetzt."
    assert d.apply("nödig") == "nödig"                                     # solo palabras enteras
    assert dialect.Dialect().apply("nöd") == "nöd"
    assert len(dialect.Dialect.load()) == 0                                # la lista empieza vacía


def test_sugerir_dialecto():
    import evaluate
    pares = [("Das ist nicht gut.", "Das ist nöd gut."), ("Ich weiss es nicht.", "Ich weiss es nöd."),
             ("Er hat etwas gesagt.", "Er hat öppis gesagt.")]
    c = evaluate.dialect_candidates(pares)
    assert c == [("nöd", "nicht", 2)], c


def test_protocolo():
    import protocol as P
    m = P.final(7, "Gott liebt uns.")
    assert m == {"v": 1, "type": "final", "seq": 7, "text": "Gott liebt uns."}
    t = P.translation(7, {"es": "Dios nos ama."}, 0.4321)
    assert t["seq"] == 7 and t["ms"] == 432 and t["tr"]["es"] == "Dios nos ama."
    assert P.parse("no es json") is None and P.parse("[1,2]") is None
    assert P.parse('{"type":"flush"}') == {"type": "flush"}


def test_el_mac_despierto_solo_cuando_hace_falta():
    try:
        from server import Awake
    except ImportError:
        return "SKIP"
    a = Awake(("sleep", "30"))
    a.keep(False)
    assert a.process is None
    a.keep(True)
    first = a.process
    a.keep(True)
    assert a.process is first and first.poll() is None
    a.keep(False)
    assert a.process is None and first.poll() is not None


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print("OK ", t.__name__)
    print(f"{len(tests)} pruebas correctas")
