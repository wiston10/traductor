#!/usr/bin/env python3
"""Whisper en su propio proceso: se simula uno que se cuelga, uno que muere y uno que no carga."""
import asyncio
import os
import tempfile
import time

import numpy as np

import asr
import asr_process as A

AUDIO = np.zeros(32000, dtype=np.float32)


class _Flaky(asr.MockTranscriber):
    """La primera vez que se usa (según un archivo) se cuelga o se muere; después funciona."""

    def __init__(self, mark: str, how: str):
        super().__init__()
        self.mark, self.how = mark, how
        self.prompt_text = "vocabulario"

    def _run(self, audio, final=True, previous=""):
        if not os.path.exists(self.mark):
            open(self.mark, "w").close()
            if self.how == "hang":
                time.sleep(60)
            os._exit(9)
        return super()._run(audio, final, previous)


def _no_model():
    raise SystemExit("Falta el modelo")


def _mark():
    return os.path.join(tempfile.mkdtemp(), "usado")


def test_whisper_colgado_se_reinicia():
    tr = A.ProcessTranscriber(_mark(), "hang", factory=_Flaky, timeout=0.5)
    try:
        async def run():
            await tr.ready()
            assert tr.state == "ready" and tr.prompt_text == "vocabulario"
            t0 = time.monotonic()
            try:
                await tr.transcribe(AUDIO)
                raise AssertionError("debía agotar el tiempo")
            except A.WhisperTimeout:
                assert time.monotonic() - t0 < 3
            assert tr.restarts == 1 and tr.state == "loading"
            return await tr.transcribe(AUDIO)                # la misma frase, otra vez
        assert "2.0 Sekunden" in asyncio.run(run())
    finally:
        tr.close()


def test_whisper_que_muere_se_reinicia():
    tr = A.ProcessTranscriber(_mark(), "die", factory=_Flaky, timeout=5)
    try:
        try:
            tr._run(AUDIO)
            raise AssertionError("debía avisar")
        except A.WhisperTimeout:
            pass
        assert "Sekunden" in tr._run(AUDIO) and tr.restarts == 1
    finally:
        tr.close()


def test_whisper_que_no_carga_lo_dice():
    tr = A.ProcessTranscriber(factory=_no_model)
    try:
        for _ in range(2):                                   # y no se queda esperando ni lo repite sin fin
            try:
                tr.wait_ready()
                raise AssertionError("debía fallar")
            except A.WhisperUnavailable as exc:
                assert "Falta el modelo" in str(exc)
        assert tr.state == "error" and tr.restarts == 0
    finally:
        tr.close()


class _SlowDisk(asr.MockTranscriber):
    """La primera carga falla porque el disco (iCloud) no entrega un archivo a tiempo."""

    def __init__(self, mark: str):
        super().__init__()
        if not os.path.exists(mark):
            open(mark, "w").close()
            raise TimeoutError(60, "Operation timed out")


def test_whisper_reintenta_si_el_disco_no_responde():
    tr = A.ProcessTranscriber(_mark(), factory=_SlowDisk)
    try:
        tr.wait_ready()
        assert tr.state == "ready" and "Sekunden" in tr._run(AUDIO)
    finally:
        tr.close()


def _slow_load(mark: str):
    """Una carga que no acaba nunca (archivo en iCloud) y anota su proceso."""
    with open(mark, "w") as f:
        f.write(str(os.getpid()))
    time.sleep(120)


def test_el_proceso_no_queda_huerfano_si_matan_al_servidor_mientras_carga():
    import subprocess
    import sys
    mark = _mark()
    code = ("import sys, time\nimport asr_process as A, test_process as T\n"
            "if __name__ == '__main__':\n    A.ProcessTranscriber(sys.argv[1], factory=T._slow_load)\n    time.sleep(60)\n")
    script = os.path.join(tempfile.mkdtemp(), "servidor.py")
    with open(script, "w") as f:
        f.write(code)
    here = os.path.dirname(os.path.abspath(__file__))
    server = subprocess.Popen([sys.executable, script, mark], env={**os.environ, "PYTHONPATH": here})
    try:
        for _ in range(200):
            if os.path.exists(mark) and os.path.getsize(mark):
                break
            time.sleep(0.05)
        with open(mark) as f:
            pid = int(f.read())
    finally:
        server.kill()
        server.wait()
    for _ in range(60):
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        if not out or out.startswith("Z"):
            return
        time.sleep(0.1)
    os.kill(pid, 9)
    raise AssertionError("el proceso de Whisper siguió vivo")
