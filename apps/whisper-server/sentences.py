"""
Construye oraciones completas con los trozos que entrega Whisper (--unir-frases). Sin dependencias.

Whisper transcribe trozos de audio y pone punto a casi todos, aunque la oración siga. Por eso solo se fía de
un punto cuando DETRÁS ya hay otra oración: lo último siempre espera al trozo siguiente. Así cada entrega son
una o varias oraciones enteras, que se traducen y se leen mejor que los trozos sueltos.
"""
from __future__ import annotations

import re

BLOCK_MIN, BLOCK_MAX = 12, 45      # palabras de cada entrega
PATIENCE = 2.4                     # una oración a medias espera hasta 2,4 veces lo elegido

SENTENCE_END = re.compile(r"[.!?][\"'»“”)\]]*$")
CUT_OFF = re.compile(r"(?:…\s*[.!?]?|\.{2,})$")          # «und er basiert …»: Whisper avisa de que la frase sigue
_BOUNDARY = re.compile(r"(?<=[.!?])[\"'»“”)\]]*\s+(?=[\"'«„“(¿¡]*[0-9A-ZÄÖÜÀÂÇÉÈÊÎÔÛ])")
_ABBREVIATION = re.compile(r"(?:\b\d{1,3}|\b[A-Za-zÄÖÜäöü]|\b(?:Dr|Prof|St|Hr|Fr|Nr|bzw|usw|ca|evtl|vgl|Kor|Mr|Mrs|Joh|Mt|Lk|Mk))\.$")
# Una oración no termina en estas palabras
_OPEN_END = set("""
der die das den dem des ein eine einen einem einer eines kein keine keinen mein meine dein seine ihre unsere unser
und oder aber sondern denn weil dass ob wenn als wie sowie bis
in im am an auf aus bei beim mit nach von vom vor zu zum zur für über unter durch gegen ohne um zwischen neben hinter
sehr ganz diese dieser dieses diesen diesem jede jeder jedes
le la les un une des du de et ou mais que qui à au aux dans sur pour avec sans par ce cette son sa ses
the a an and or but that which of to in on at for with from by this these his her their our
""".split())
_VERBS = set("""ist war sind waren hat hatte wird wurde kann soll sollte muss will mag darf gab kam ging stand lag sah fand zog
bin bist sei wäre habe hätte würde konnte weiss weiß tut geht nahm sprach schrieb hiess hieß liess ließ blieb hielt rief half
fiel trug lief las ass starb wuchs glaube denke sage heisst heißt""".split())
_NOT_VERBS = set("""den einen meinen deinen seinen ihren unseren euren keinen diesen jenen jeden allen vielen anderen
unten oben hinten draussen gegen neben zwischen wegen selbst erst fast nicht jetzt seit mit gut weit heute seiten
bitte heute heut echt recht leicht damit somit insgesamt überhaupt dort fort sofort bereit""".split())


def split_sentences(text: str) -> list[str]:
    """Las oraciones de un texto (sin partir en «1. Korinther», «z. B.», «Dr.»…)."""
    out, start = [], 0
    for m in _BOUNDARY.finditer(text):
        if _ABBREVIATION.search(text[start:m.start()]) or CUT_OFF.search(text[start:m.start()]):
            continue
        out.append(text[start:m.end()].strip())
        start = m.end()
    if text[start:].strip():
        out.append(text[start:].strip())
    return out


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", text)


def _no_verb(sentence: str) -> bool:
    """«Auf den Feldern rund um die Stadt herum.»: alemán sin nada que parezca un verbo. Aproximado."""
    for w in _words(sentence):
        if w.lower() in _VERBS or (w.islower() and w not in _NOT_VERBS and w not in _OPEN_END
                                   and re.search(r"(?:t|te|ten|en|st)$", w)):
            return False
    return True


def unfinished(text: str, src: str = "de") -> bool:
    """¿A la última oración le falta algo, aunque lleve punto?"""
    last = (split_sentences(text) or [""])[-1]
    words = _words(last)
    if not words or not SENTENCE_END.search(last) or CUT_OFF.search(last):
        return True
    if re.search(r"[!?]\W*$", last):
        return False
    return words[-1] in _OPEN_END or (src == "de" and len(words) >= 4 and _no_verb(last))


def join_pieces(before: str, after: str, src: str = "de") -> str:
    """Pega un trozo nuevo a lo anterior; si la oración seguía, sin el punto que puso Whisper."""
    before, after = before.strip(), after.strip()
    if not before or not after:
        return before or after
    question = re.search(r"[!?]\W*$", before) and not CUT_OFF.search(before)
    if question or not (after[:1].islower() or unfinished(before, src)):
        return f"{before} {after}"
    clean = re.sub(r"[\s.…]+$", "", before)
    done = SENTENCE_END.search(before) and not CUT_OFF.search(before)
    if done and not after[:1].islower() and _words(clean)[-1:] and _words(clean)[-1] not in _OPEN_END:
        return f"{clean}, {after}"                        # sin verbo: es el principio de lo que viene
    return f"{clean} {after}"


class Builder:
    """Acumula trozos y entrega (texto, fin, primera palabra). El reloj se le pasa: se prueba sin esperar."""

    def __init__(self, wait: float, src: str = "de"):
        self.wait, self.src = wait, src
        self.text = ""
        self.t_piece = 0.0                                # cuándo llegó el último trozo
        self.t_end: float | None = None
        self.t_first: float | None = None

    def add(self, piece: str, now: float, t_end: float | None = None, t_first: float | None = None) -> list[tuple]:
        if not self.text:
            self.t_first = t_first
        self.text = join_pieces(self.text, piece, self.src)
        self.t_piece, self.t_end = now, t_end
        parts = split_sentences(self.text)
        head = " ".join(parts[:-1])
        if len(head.split()) >= BLOCK_MIN:
            out = (head, t_end, self.t_first)
            self.text, self.t_first = parts[-1], t_first
            return [out]
        return self.take() if len(self.text.split()) > BLOCK_MAX else []

    def due(self, now: float, quiet: bool) -> list[tuple]:
        """¿Ya no se espera más? `quiet`: el predicador calla. Si sigue hablando, lo inacabado espera algo más."""
        age = now - self.t_piece
        if not self.text or age < self.wait:
            return []
        ready = quiet or (len(self.text.split()) >= 4 and not unfinished(self.text, self.src))
        return self.take() if ready or age >= self.wait * PATIENCE else []

    def take(self) -> list[tuple]:
        out = [(self.text, self.t_end, self.t_first)] if self.text else []
        self.text = ""
        return out
