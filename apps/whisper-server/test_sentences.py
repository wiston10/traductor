#!/usr/bin/env python3
"""Pruebas de cómo se construyen las oraciones (frases reales de Whisper del 27.12.2026)."""


def test_pegar_trozos():
    from sentences import join_pieces as j
    assert j("Wie das Gold im Feuer gereinigt wird.", "muss auch euer Glaube geprüft werden.") == \
        "Wie das Gold im Feuer gereinigt wird muss auch euer Glaube geprüft werden."
    assert j("und er basiert …", "in jedem Christenleben.") == "und er basiert in jedem Christenleben."
    assert j("Statt ….", "So zu handeln.") == "Statt So zu handeln." and j("Und Jesus", "Christus") == "Und Jesus Christus"
    assert j("Das fehlt nicht.", "Vom Himmel.") == "Das fehlt nicht. Vom Himmel." and j("", "Amen.") == "Amen."
    assert j("Verstehst du?", "ja") == "Verstehst du? ja"
    # sin verbo, el punto era falso
    assert j("Auf den Feldern rund um die Stadt herum.", "Sie weiden Schafe.") == \
        "Auf den Feldern rund um die Stadt herum, Sie weiden Schafe."


def test_partir_en_oraciones():
    from sentences import split_sentences as s
    assert s("Gott ist gut. Er liebt uns! Und du?") == ["Gott ist gut.", "Er liebt uns!", "Und du?"]
    assert len(s("Wir lesen 1. Korinther 13, z. B. den Anfang. Dr. Meier kommt.")) == 2
    assert s("Das war gut. 1989 fand man es.") == ["Das war gut.", "1989 fand man es."]
    assert s("") == [] and s("ohne Punkt") == ["ohne Punkt"]


def test_entrega_oraciones_enteras():
    from sentences import BLOCK_MAX, Builder
    b = Builder(5)
    assert b.add("Trinkwasser war in dieser Stadt sehr rar und teuer für alle Menschen dort.", 0, 1.0, 0.1) == []
    out = b.add("Diese Stadt lag an einem", 6, 6.0, 5.0)
    assert out == [("Trinkwasser war in dieser Stadt sehr rar und teuer für alle Menschen dort.", 6.0, 0.1)]
    assert b.due(12, quiet=False) == []                       # a medias y sigue hablando: espera
    assert b.add("grossen Fluss.", 13, 13.0, 12.0) == []
    assert b.due(17, quiet=False) == [] and b.due(18.1, quiet=False)[0][0] == "Diese Stadt lag an einem grossen Fluss."
    b.add("Und dann kam der", 20)
    assert b.due(26, quiet=True) == [("Und dann kam der", None, None)]       # calló: no se queda dentro
    b.add("Und dann kam der", 30)
    assert b.due(42.1, quiet=False)                           # ni espera sin fin
    out = b.add("wort " * (BLOCK_MAX + 1), 50)
    assert len(out) == 1 and not b.text


def test_trozos_minimos():
    import numpy as np
    from segmenter import SAMPLE_RATE, Segmenter

    def pcm(sec, vol):
        t = np.arange(int(sec * SAMPLE_RATE)) / SAMPLE_RATE
        return (vol * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16).tobytes()

    def cuts(*parts):
        seg, out = Segmenter(0, 0.8, 12.0, min_seg=5.0), []
        for sec, vol in parts:
            for _ in range(int(round(sec / 0.1))):
                seg.add(pcm(0.1, vol))
                kind, audio = seg.decide(0)
                if kind:
                    out.append(len(audio) / SAMPLE_RATE)
        return out
    assert len(cuts((1, 0), (2, .3), (1, 0), (2.5, .3), (1, 0))) == 1        # la pausa de los 2 s no corta
    assert len(cuts((1, 0), (2, .3), (2.5, 0), (2.5, .3), (1, 0))) == 1      # una pausa larga, sí
