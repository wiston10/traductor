// Da a la página las voces del móvil con la misma forma que `speechSynthesis` del navegador.
(() => {
  const app = window.TraductorApp;
  if (!app || window.speechSynthesis) return;
  const pending = new Map();
  let last = 0;
  class Utterance { constructor(text) { Object.assign(this, { text, lang: "", voice: null, rate: 1, volume: 1, onend: null, onerror: null }); } }
  const synth = {
    onvoiceschanged: null,
    getVoices() { try { return JSON.parse(app.voices()); } catch { return []; } },
    speak(u) { pending.set(++last, u); app.speak(last, u.text, u.voice ? u.voice.voiceURI : "", u.lang || "", u.rate, u.volume); },
    cancel() { pending.clear(); app.cancel(); }
  };
  window.__vocesListas = () => { if (synth.onvoiceschanged) synth.onvoiceschanged(); };
  window.__vozFin = (id, what) => {
    const u = pending.get(id);
    pending.delete(id);
    if (!u) return;
    if (what === "end") { if (u.onend) u.onend({}); } else if (u.onerror) u.onerror({ error: "synthesis-failed" });
  };
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  Object.defineProperty(window, "SpeechSynthesisUtterance", { value: Utterance, configurable: true });
})();
