#!/usr/bin/env python3
"""
Informe de rendimiento de una sesión (p. ej. el culto de prueba).

  .venv/bin/python report.py              # la sesión más reciente de metrics/
  .venv/bin/python report.py metrics/2026-11-29_093012.jsonl

Responde a: ¿Whisper fue rápido todo el culto o se ralentizó al calentarse el Mac?
¿Cuánto tardaron las ideas? ¿Cuántas veces se pausaron para proteger la transcripción?
¿Llegó la traducción a los móviles en menos de 3 s en el 90 % de las frases (paso 5)?
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SLOW_S = 2.5          # un paso de Whisper por encima de esto se nota como retraso
TRAMO_MIN = 10


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))]


def load(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def main() -> None:
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    else:
        files = sorted((HERE / "metrics").glob("*.jsonl"))
        if not files:
            print("No hay registros en metrics/. Arranca el servidor y usa el apuntador primero.")
            return
        path = files[-1]
    events = load(path)
    whisper = [e for e in events if e.get("ev") == "whisper"]
    ideas = [e for e in events if e.get("ev") == "idea"]
    start = next((e for e in events if e.get("ev") == "start"), {})
    if not whisper and not ideas and not any(e.get("ev") == "latency" for e in events):
        print(f"{path.name}: la sesión no tiene datos (¿se llegó a pulsar «Empezar»?).")
        return

    dur = max(e["t"] for e in events) / 60
    print(f"Sesión {path.stem} · {dur:.0f} min · modelo de ideas: {start.get('idea_model', '?')}\n")

    print(f"{'Tramo':<12}{'Whisper típico':>15}{'peor (p90)':>12}{'pasos lentos':>14}"
          f"{'Ideas':>8}{'idea típica':>13}{'pausas':>8}")
    tramos = int(dur // TRAMO_MIN) + 1
    firsts, lasts = [], []
    for i in range(tramos):
        a, b = i * TRAMO_MIN * 60, (i + 1) * TRAMO_MIN * 60
        w = [e["took_s"] for e in whisper if a <= e["t"] < b]
        ok = [e["ms"] / 1000 for e in ideas if a <= e["t"] < b and e.get("result") == "ok"]
        paused = sum(1 for e in ideas if a <= e["t"] < b and e.get("result") == "paused")
        if not w and not ok and not paused:
            continue
        slow = sum(1 for x in w if x > SLOW_S)
        if not firsts:
            firsts = w
        lasts = w or lasts
        print(f"{f'{i * TRAMO_MIN}-{(i + 1) * TRAMO_MIN} min':<12}"
              f"{(f'{statistics.median(w):.2f} s' if w else '—'):>15}"
              f"{(f'{pct(w, 90):.2f} s' if w else '—'):>12}"
              f"{(f'{100 * slow / len(w):.0f} %' if w else '—'):>14}"
              f"{len(ok):>8}"
              f"{(f'{statistics.median(ok):.1f} s' if ok else '—'):>13}"
              f"{paused:>8}")

    all_w = [e["took_s"] for e in whisper]
    finals = [e for e in whisper if e.get("kind") == "final"]
    partials = [e for e in whisper if e.get("kind") == "partial"]
    audio_total = sum(e.get("audio_s", 0) for e in finals)
    print(f"\nActividad: {len(finals)} frases definitivas ({audio_total / 60:.1f} min de voz), "
          f"{len(partials)} pasos provisionales, {len(ideas)} peticiones de idea.")
    if finals:
        tf = [e["took_s"] for e in finals]
        print(f"  Frase definitiva: {statistics.median([e.get('audio_s', 0) for e in finals]):.1f} s de audio, "
              f"tarda {statistics.median(tf):.2f} s en transcribirse (peor {pct(tf, 90):.2f} s).")
    if partials:
        tp = [e["took_s"] for e in partials]
        print(f"  Paso provisional: tarda {statistics.median(tp):.2f} s (peor {pct(tp, 90):.2f} s).")
    if dur > 3 and len(finals) < dur * 3:
        print("  ⚠ Muy pocas frases para el tiempo transcurrido: ¿hubo poca voz (música, silencio), "
              "volumen bajo, o se quedó parado?")
    ok_all = [e["ms"] / 1000 for e in ideas if e.get("result") == "ok"]
    counts = {r: sum(1 for e in ideas if e.get("result") == r) for r in ("ok", "empty", "paused", "error", "busy")}
    print("\nConclusiones:")
    if all_w:
        slow_pct = 100 * sum(1 for x in all_w if x > SLOW_S) / len(all_w)
        verdict = "bien" if slow_pct < 5 else "justo" if slow_pct < 20 else "lento: el Mac no da abasto"
        print(f"  · Whisper: {statistics.median(all_w):.2f} s por paso, {slow_pct:.0f} % de pasos lentos → {verdict}.")
        if firsts and lasts and statistics.median(lasts) > 1.4 * statistics.median(firsts):
            print(f"  · Se ralentizó con el tiempo ({statistics.median(firsts):.2f} s → {statistics.median(lasts):.2f} s): "
                  "probablemente el Mac se calentó. Prueba con el Mac sobre una superficie fresca, "
                  "enchufado, o sin modo idea.")
    lat = [e["ms"] / 1000 for e in events if e.get("ev") == "latency"]
    if lat:
        goal = 3.0 + (start.get("unir") or 0)          # la espera elegida para unir frases no cuenta en contra
        within = 100 * sum(1 for x in lat if x < goal) / len(lat)
        langs = max(e.get("langs", 0) for e in events if e.get("ev") == "latency")
        ok = "cumple" if within >= 90 else "NO cumple"
        print(f"  · Retraso hasta la traducción (fin de la frase → móviles): típico {statistics.median(lat):.1f} s, "
              f"peor (p90) {pct(lat, 90):.1f} s · {within:.0f} % en menos de {goal:.0f} s → {ok} el objetivo del 90 % "
              f"(hasta {langs} idiomas a la vez).")
    if ideas:
        if ok_all:
            print(f"  · Ideas: {counts['ok']} mostradas, típico {statistics.median(ok_all):.1f} s "
                  f"(peor {pct(ok_all, 90):.1f} s).")
        print(f"  · Sin contenido: {counts['empty']} · en pausa para proteger la transcripción: {counts['paused']} · "
              f"errores: {counts['error']}.")
        if counts["paused"] > 0.2 * max(1, len(ideas)):
            print("  · Muchas pausas: el modo idea compite demasiado con Whisper en este Mac.")
    else:
        print("  · El modo idea no se usó en esta sesión.")


if __name__ == "__main__":
    main()
