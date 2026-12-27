"""
Corte del audio en directo en frases.

Sin dependencias pesadas (solo numpy): se prueba sin el modelo.
"""
from __future__ import annotations

import math

import numpy as np

SAMPLE_RATE = 16000
FRAME = 480  # 30 ms
LONG_PAUSE = 2.0          # una pausa así siempre cierra la frase
MAX_BUFFER_S = 300        # 5 minutos de audio en espera, como mucho


def level_db(audio: np.ndarray) -> float:
    """Nivel (dBFS) de las partes con voz: media de la energía del 30 % de tramos más fuertes."""
    n = len(audio) // FRAME
    if n == 0:
        return -120.0
    frames = audio[: n * FRAME].reshape(n, FRAME)
    rms = np.sqrt((frames ** 2).mean(axis=1) + 1e-12)
    top = np.sort(rms)[-max(1, int(n * 0.3)):]
    return 20 * math.log10(float(top.mean()) + 1e-12)


class Segmenter:
    """
    Acumula audio y decide cuándo transcribir:
      - cada `partial_every` s: texto provisional del segmento actual (0 = desactivado)
      - tras `silence` s de pausa: cierra la frase (texto definitivo)
      - si nadie hace pausa (predicador rápido): corta como máximo a `max_seg` s,
        en el punto más silencioso de los últimos segundos, para no partir palabras.
      - si hay audio atrasado (el modelo tardó o se atascó), corta en la pausa que hubo dentro,
        nunca lo entrega todo junto: Whisper pierde texto con trozos largos. Mientras haya
        mucho atraso, los trozos pueden ser algo mayores (`backlog_max`) para alcanzar el
        directo: cada paso cuesta casi lo mismo dure 3 s o 12 s.
      - puerta de volumen (`gate_db`): una «frase» más floja que eso no se manda al modelo
        (ruido de la sala, música de fondo muy baja). Ahorra trabajo y evita textos inventados.
    """

    def __init__(self, partial_every: float, silence: float, max_seg: float, gate_db: float | None = None,
                 min_seg: float = 0.0):
        self.partial_every = partial_every
        self.silence = silence
        self.max_seg = max_seg
        self.gate_db = gate_db
        self.min_seg = min_seg   # una pausa antes de esto no corta (salvo que dure LONG_PAUSE)
        self.backlog_max = max(max_seg, min(12.0, 2 * max_seg))
        self.last_reason = ""    # por qué se cortó la última frase: «pausa» o «tope»
        self.last_first_word = 0.0    # hace cuántos segundos (de audio) empezó a hablarse
        self.speaking = False    # ¿hay voz en el último medio segundo?
        self.idle = True         # en el búfer no queda voz por transcribir
        self.lost_s = 0.0        # audio tirado por no caber (Whisper parado mucho rato)
        self.gated = 0           # frases descartadas por la puerta de volumen
        self.buf = np.zeros(0, dtype=np.float32)
        self.noise = 0.004       # nivel de ruido de fondo (se adapta)
        self.last_partial = 0.0
        self.last_partial_text = ""
        self.last_partial_len = 0
        self.step_cost = 0.0     # cuánto tardó el último paso (s)

    def note_cost(self, seconds: float) -> None:
        # media móvil del tiempo de inferencia
        self.step_cost = seconds if self.step_cost == 0 else 0.7 * self.step_cost + 0.3 * seconds

    def add(self, pcm: bytes) -> None:
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        self.buf = np.concatenate([self.buf, samples])
        extra = len(self.buf) - MAX_BUFFER_S * SAMPLE_RATE
        if extra > 0:                            # no llenar la memoria del Mac: se pierde lo más viejo
            self.buf = self.buf[extra:]
            self.lost_s += extra / SAMPLE_RATE

    @property
    def seconds(self) -> float:
        return len(self.buf) / SAMPLE_RATE

    def _frame_rms(self) -> np.ndarray:
        n = len(self.buf) // FRAME
        if n == 0:
            return np.zeros(0)
        frames = self.buf[: n * FRAME].reshape(n, FRAME)
        return np.sqrt((frames ** 2).mean(axis=1) + 1e-12)

    def _passes_gate(self, audio: np.ndarray) -> bool:
        if self.gate_db is None or level_db(audio) >= self.gate_db:
            return True
        self.gated += 1
        return False

    def decide(self, now: float):
        """Devuelve ("final", audio) | ("partial", audio) | (None, None)."""
        rms = self._frame_rms()
        if len(rms) == 0:
            return None, None
        # Ruido de fondo adaptativo: percentil bajo de la energía reciente
        self.noise = 0.95 * self.noise + 0.05 * float(np.percentile(rms[-100:], 10))
        # Suelo bajo: el audio de una pestaña con el volumen del vídeo bajado llega flojo
        threshold = max(0.003, self.noise * 3.0)
        speech = rms > threshold

        self.idle = not speech.any()
        if self.idle:
            self.speaking = False
            # Solo silencio: no acumular indefinidamente
            if self.seconds > 2.0:
                self.buf = self.buf[-int(0.3 * SAMPLE_RATE):]
            return None, None

        per_s = SAMPLE_RATE / FRAME
        self.speaking = bool(speech[-int(0.5 * per_s):].any())
        self.last_first_word = (len(rms) - int(np.argmax(speech))) / per_s
        trailing_s = (int(np.argmax(speech[::-1]))) / per_s          # silencio al final

        # Con atraso se admiten trozos algo mayores y se elige la ÚLTIMA pausa que quepa;
        # al día, la primera (la frase sale en cuanto termina).
        behind = self.seconds > 2 * self.max_seg
        limit = self.backlog_max if behind else self.max_seg
        cuts = self._pauses(speech, int(round(self.silence * per_s)))
        if self.min_seg:
            long = self._pauses(speech, int(round(max(LONG_PAUSE, self.silence) * per_s)))
            cuts = sorted({c for c in cuts if c / per_s >= self.min_seg + self.silence} | set(long))
        fitting = [c for c in cuts if c / per_s <= limit + self.silence]
        if fitting:
            end = fitting[-1] if behind else fitting[0]
            if end >= len(rms):
                n = len(self.buf)                                    # la pausa es la del final
            else:
                n = end * FRAME
            audio = self._cut(n)
            self.last_reason = "pausa"
            # Menos de 0,25 s de voz (tos, golpe, ruido): Whisper solo "inventaría" texto
            if speech[:end].sum() / per_s < 0.25 or not self._passes_gate(audio):
                return None, None
            return "final", audio

        if self.seconds >= self.max_seg:
            # Nadie hizo pausa: cortar en el marco más silencioso de los 2 s anteriores al límite
            stop = min(len(rms), int(limit * per_s))
            start = max(0, stop - int(2.0 * per_s))
            cut_frame = start + int(np.argmin(rms[start:stop]))
            audio = self._cut(max(cut_frame, 1) * FRAME)
            self.last_reason = "tope"
            return ("final", audio) if self._passes_gate(audio) else (None, None)

        # Intervalo adaptativo: nunca pedir parciales más rápido de lo que el Mac
        # puede procesarlos (deja hueco para que los finales no esperen).
        if self.partial_every <= 0:          # texto provisional desactivado: solo frases definitivas
            return None, None
        # Si ya empieza una pausa, la frase definitiva es inminente: un paso provisional
        # ahora solo la retrasaría (el modelo hace una cosa a la vez).
        if trailing_s >= 0.2:
            return None, None
        interval = max(self.partial_every, self.step_cost * 1.5)
        grown = len(self.buf) - self.last_partial_len >= int(0.4 * SAMPLE_RATE)
        if now - self.last_partial >= interval and self.seconds >= 0.6 and grown:
            self.last_partial = now
            self.last_partial_len = len(self.buf)
            return "partial", self.buf.copy()

        return None, None

    @staticmethod
    def _pauses(speech: np.ndarray, need: int) -> list[int]:
        """Marcos donde termina de cumplirse cada pausa de `need` marcos que venga DESPUÉS de voz."""
        out: list[int] = []
        run, heard = 0, False
        for i, v in enumerate(speech):
            if v:
                run, heard = 0, True
            elif heard:
                run += 1
                if run == need:
                    out.append(i + 1)
        if out and run >= need:                  # la última pausa llega hasta el final del audio
            out[-1] = len(speech)
        return out

    def flush_parts(self) -> list[np.ndarray]:
        """Lo pendiente al parar, en trozos que Whisper pueda procesar enteros."""
        parts = []
        while self.seconds > self.backlog_max:
            before = len(self.buf)
            _kind, audio = self.decide(0.0)
            if audio is not None:
                parts.append(audio)
            if len(self.buf) == before:          # nada más que cortar
                break
        rest = self.flush()
        return parts + ([rest] if rest is not None else [])

    def flush(self) -> np.ndarray | None:
        """Entrega todo lo pendiente (si tiene algo de voz) y vacía el búfer."""
        rms = self._frame_rms()
        has_speech = len(rms) and (rms > max(0.003, self.noise * 3.0)).sum() * FRAME / SAMPLE_RATE >= 0.25
        audio = self._cut(len(self.buf))
        return audio if has_speech and self._passes_gate(audio) else None

    def _cut(self, n: int) -> np.ndarray:
        audio, self.buf = self.buf[:n], self.buf[n:]
        self.last_partial = 0.0
        self.last_partial_len = 0
        self.last_partial_text = ""
        return audio
