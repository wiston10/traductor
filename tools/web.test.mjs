// Pruebas de los módulos de la página, sin navegador.  Uso: node --test tools/*.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, test } from "node:test";

for (const f of ["glosario", "enlace"]) {
  (0, eval)(readFileSync(new URL(`../apps/web/js/${f}.js`, import.meta.url), "utf8"));
}
const { glosario, AudioQueue, ServerLink } = globalThis.Apuntador;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

test("glosario: respeta mayúsculas y contexto, y lo propio manda", () => {
  const g = glosario.compile({ Pont: "Ponto", Eve: "Eva", Jesaja: "Isaías", Ai: "Hai", "Heiliger Geist": "Espíritu Santo" },
    { pfarrei: "parroquia", Jesaja: "Isaías (libro)" });
  assert.equal(g("le pont est long"), "le pont est long");
  assert.equal(g("On Christmas Eve we sing. Eve ate."), "On Christmas Eve we sing. Eva ate.");
  assert.equal(g("AI hilft"), "AI hilft");
  assert.equal(g("JESAJA und die Pfarrei"), "Isaías (libro) und die parroquia");
  assert.equal(g("der Heiliger  Geist wirkt"), "der Espíritu Santo wirkt");
  assert.equal(glosario.compile({}, {})("igual"), "igual");
});

test("glosario: la tabla cambia solo su pareja de idiomas y conserva comentarios", () => {
  const text = "# nota mía\n[de>es]\nAlt = viejo\n# otra nota\n\n[fr>es]\nPasteur = pastor";
  const out = glosario.replacePair(text, "de>es", [["Neu", "nuevo"]]);
  assert.deepEqual(glosario.parse(out), { "de>es": { Neu: "nuevo" }, "fr>es": { Pasteur: "pastor" } });
  assert.match(out, /# nota mía/); assert.match(out, /# otra nota/);
  assert.deepEqual(glosario.parse(glosario.replacePair("", "de>en", [["A", "b"]])), { "de>en": { A: "b" } });
});

test("cola de audio: guarda hasta el límite y cuenta lo que se pierde", () => {
  const q = new AudioQueue(1);                                   // 1 s = 32 000 bytes
  for (let i = 0; i < 15; i++) q.push(new ArrayBuffer(3200));     // 1,5 s
  const got = []; q.drain((b) => got.push(b.byteLength));
  assert.equal(got.length, 10); assert.equal(q.takeLost(), 0.5); assert.equal(q.takeLost(), 0);
});

class FakeWS {
  static all = []; static refuse = false;
  constructor() {
    this.sent = []; this.readyState = 0; this.bufferedAmount = 0; FakeWS.all.push(this);
    setTimeout(() => { if (FakeWS.refuse) this.onerror && this.onerror(); else { this.readyState = 1; this.onopen && this.onopen(); } }, 5);
  }
  send(d) { this.sent.push(typeof d === "string" ? JSON.parse(d) : d.byteLength); }
  close() { this.readyState = 3; }
  drop() { this.readyState = 3; this.onclose && this.onclose(); }
  say(m) { this.onmessage && this.onmessage({ data: JSON.stringify(m) }); }
}

test("reconexión: se presenta otra vez y manda el audio que esperaba, en orden", async () => {
  FakeWS.all = [];
  const log = [];
  const link = new ServerLink({ url: "ws://x", WebSocketImpl: FakeWS, hello: () => ({ type: "config" }),
    onMessage: (m) => log.push(m.type), onDown: () => log.push("down"), onUp: (s) => log.push(`up ${s}`) });
  await link.open();
  link.sendAudio(new ArrayBuffer(100));
  FakeWS.all[0].drop();
  link.sendAudio(new ArrayBuffer(200)); link.sendAudio(new ArrayBuffer(300));
  await sleep(700);
  link.sendAudio(new ArrayBuffer(400));
  assert.deepEqual(FakeWS.all[0].sent, [{ type: "config" }, 100]);
  assert.deepEqual(FakeWS.all[1].sent, [{ type: "config" }, 200, 300, 400]);
  assert.deepEqual(log, ["down", "up 0"]);
  // «Parar»: espera a que el servidor entregue lo último
  const closed = link.close({ flush: true, ms: 2000 });
  FakeWS.all[1].say({ type: "final" }); FakeWS.all[1].say({ type: "flushed" });
  assert.equal(await closed, true);
  assert.deepEqual(log.slice(2), ["final", "flushed"]);
  assert.deepEqual(FakeWS.all[1].sent.at(-1), { type: "flush" });
});

test("reconexión: insiste mientras el servidor no vuelve y se detiene al parar", async () => {
  FakeWS.all = [];
  const link = new ServerLink({ url: "ws://x", WebSocketImpl: FakeWS, hello: () => ({}), onMessage() {}, onDown() {}, onUp() {} });
  await link.open();
  FakeWS.refuse = true;
  FakeWS.all[0].drop();
  await sleep(1700);                                             // intentos a los 0,5 s y 1,5 s
  assert.equal(FakeWS.all.length, 3);
  await link.close();
  FakeWS.refuse = false;
  await sleep(2300);
  assert.equal(FakeWS.all.length, 3);
});

test("si el servidor no está arrancado, la primera conexión lo dice", async () => {
  FakeWS.refuse = true;
  const link = new ServerLink({ url: "ws://x", WebSocketImpl: FakeWS, hello: () => ({}), onMessage() {} });
  await assert.rejects(link.open(), /no responde/);
  FakeWS.refuse = false;
});

// --- «Escuchar»: la voz en el móvil del oyente ---
const paginas = ["web/oyente.html", "puente/index.html"].map((f) => readFileSync(new URL(`../apps/${f}`, import.meta.url), "utf8"));
const trozo = (html, a, b) => html.slice(html.indexOf(a), html.indexOf(b, html.indexOf(a)));
const Lector = new Function(trozo(paginas[0], "class Lector", "// </voz>") + "; return Lector;")();
const lectores = [];
after(() => lectores.forEach((l) => l.stop()));                       // sin esto, sus temporizadores no dejan terminar
class Frase { constructor(text) { this.text = text; } }
function movil(voices = [{ lang: "es-ES", localService: true }]) {
  const said = [], notes = [];
  const synth = { getVoices: () => voices, cancelled: 0, speak: (u) => said.push(u), cancel() { this.cancelled++; } };
  const lector = new Lector({ synth, Utterance: Frase, onVoice: (ok) => notes.push(ok), onBlocked: () => notes.push("blocked") });
  lectores.push(lector);
  lector.buffer = 0;                                                 // el colchón tiene su propia prueba
  return { lector, said, notes, synth, texts: () => said.map((u) => u.text) };
}

test("escuchar: las dos páginas llevan la misma voz y los mismos textos", () => {
  for (const [a, b] of [["// <voz>", "// </voz>"], ["const UI = {", "const t ="], ["// --- botón «Escuchar»", "for (const [code"]]) {
    assert.ok(trozo(paginas[0], a, b).length > 200);
    assert.equal(trozo(paginas[0], a, b), trozo(paginas[1], a, b));
  }
  const UI = new Function(trozo(paginas[0], "const UI = {", "const t =") + "; return UI;")();
  for (const [code, texts] of Object.entries(UI)) assert.deepEqual(Object.keys(texts).sort(), Object.keys(UI.es).sort(), code);
});

test("escuchar: empieza por lo nuevo, en orden y sin repetir", () => {
  const { lector, said, texts } = movil();
  lector.push(1, "vieja");
  lector.start("es", "Escuchar");
  lector.push(1, "vieja"); lector.push(2, "dos"); lector.push(3, "tres"); lector.push(2, "dos");
  assert.deepEqual(texts(), ["Escuchar"]);
  said[0].onend();
  lector.push(4, "cuatro"); said[1].onend(); said[1].onend(); said[2].onend();
  assert.deepEqual(texts(), ["Escuchar", "dos tres", "cuatro"]);      // lo que esperaba, seguido
  assert.equal(said[1].lang, "es-ES");
  lector.newEvent(); lector.push(1, "otro evento");
  assert.equal(texts().at(-1), "otro evento");
  lector.stop(); lector.push(2, "callado");
  assert.equal(texts().at(-1), "otro evento");
});

test("escuchar: con retraso acelera y después salta a lo más reciente", () => {
  const { lector, said } = movil();
  lector.start("es", "Escuchar");
  const frase = "palabra ".repeat(14).trim();                        // unos 8 s
  const cerca = (u, rate) => assert.ok(Math.abs(u.rate - rate) < 0.001, `${u.rate} y no ${rate}`);
  lector.push(1, frase + " 1"); said[0].onend();
  cerca(said[1], 0.9);                                               // sin nada detrás no corre, aunque sea larga
  lector.push(2, frase + " 2"); lector.push(3, frase + " 3"); lector.push(4, frase + " 4"); lector.push(5, frase + " 5"); said[1].onend();
  cerca(said[2], 0.9 * 1.1);
  for (let i = 6; i < 14; i++) lector.push(i, frase + " " + i);
  assert.ok(lector.lag() <= Lector.SALTAR);
  assert.equal(lector.queue.at(-1).seq, 13);
  lector.speed = 0.75; said[2].onend();
  assert.ok(Number(said[3].text.split(" ").at(-1)) > 3);
  assert.ok(said[3].rate < 0.95);
});

test("escuchar: usa la voz elegida, y avisa de cuándo habla", () => {
  const { lector, said } = movil([{ name: "Mónica", voiceURI: "m", lang: "es-ES", localService: true },
    { name: "Paulina", voiceURI: "p", lang: "es-MX", localService: true }]);
  const seen = []; lector.onSpeak = (text) => seen.push(text);
  lector.choice = "p"; lector.start("es", "Escuchar"); lector.push(1, "hola");
  assert.equal(said[0].voice.name, "Paulina"); assert.equal(said[0].lang, "es-MX");
  lector.choice = "ya no existe"; said[0].onend(); assert.equal(said[1].voice.name, "Mónica");
  said[1].onend(); assert.deepEqual(seen, ["Escuchar", "hola", ""]);
});

test("escuchar: una frase larga se lee entera, en trozos", () => {
  const largo = "Dios es bueno, y su misericordia es para siempre; ".repeat(12).trim();
  const parts = Lector.split(largo);
  assert.ok(parts.length > 2 && parts.every((p) => p.length <= Lector.TROZO));
  assert.equal(parts.join(" "), largo);
  assert.equal(Lector.split("神".repeat(400)).join("").length, 400);
  assert.deepEqual(Lector.split("…"), []);
});

test("escuchar: sin voz para el idioma avisa; al cambiar de idioma se calla y sigue con la otra", () => {
  const { lector, said, notes, synth, texts } = movil();
  lector.start("bn", "x"); lector.push(1, "a");
  assert.equal(said.length, 0); assert.equal(notes.at(-1), false);
  lector.setLang("es"); lector.push(2, "hola");
  assert.equal(notes.at(-1), true); assert.deepEqual(texts(), ["hola"]);
  lector.setLang("bn"); assert.equal(synth.cancelled, 1);
  said[0].onerror({ error: "interrupted" });                          // aviso tardío de lo que se calló
  assert.equal(lector.current, null);
  const mudo = movil(); mudo.lector.synth = undefined; mudo.lector.start("es", "x");
  assert.deepEqual(mudo.notes, [false]);
});

test("escuchar: si el móvil no deja sonar se apaga; si no avisa al terminar, sigue", (ctx) => {
  ctx.mock.timers.enable({ apis: ["setTimeout"] });
  const a = movil(); a.lector.start("es", "x"); a.said[0].onerror({ error: "not-allowed" });
  assert.equal(a.lector.on, false); assert.equal(a.notes.at(-1), "blocked");
  const b = movil(); b.lector.start("es", "uno"); b.lector.push(1, "dos");
  ctx.mock.timers.tick(10000);
  assert.deepEqual(b.texts(), ["uno", "dos"]);
  b.lector.stop();
});

test("escuchar: prefiere una voz natural y del propio móvil", () => {
  const { lector } = movil([{ name: "Google español", lang: "es-ES", localService: false },
    { name: "Eddy (Spanish (Spain))", lang: "es-ES", localService: true }, { name: "Mónica", lang: "es-ES", localService: true },
    { name: "Anna", lang: "de-DE", localService: true, default: true }]);
  assert.equal(lector.voice().name, "Mónica");
  lector.lang = "fr"; assert.equal(lector.voice(), null);
  lector.synth = { getVoices: () => [] }; assert.equal(lector.voice(), undefined);
});

test("escuchar: la voz natural suena en orden; si falla o tarda, lee el móvil", (ctx) => {
  ctx.mock.timers.enable({ apis: ["setTimeout"] });
  const { lector, texts } = movil();
  const played = [];
  lector.player = { play: (id, rate, ok, fail) => played.push({ id, rate, ok, fail }), stop() { this.stopped = true; } };
  lector.cloud = true; lector.on = true; lector.lang = "es";
  lector.push(1, "uno", "wait"); lector.push(2, "dos", "b");
  assert.equal(played.length, 0);                                    // la 2 no adelanta a la 1
  lector.ready(1, "a"); assert.deepEqual(played.map((p) => p.id), ["a"]);
  assert.ok(Math.abs(played[0].rate - 1) < 0.001);
  played[0].ok(); played[0].ok(); assert.ok(played[1].rate < 0.95);   // la última, algo más despacio
  assert.deepEqual(played.map((p) => p.id), ["a", "b"]);
  played[1].fail(); assert.deepEqual(texts(), ["dos"]);              // no se pudo oír: la lee el móvil
  lector.current.onend();
  lector.push(3, "tres", "wait"); lector.ready(3, ""); assert.equal(texts().at(-1), "tres");
  lector.current.onend();
  lector.push(4, "cuatro", "wait"); ctx.mock.timers.tick(Lector.ESPERA); assert.equal(texts().at(-1), "cuatro");
  lector.current.onend();
  lector.push(5, "cinco", "e"); lector.stop();
  assert.ok(lector.player.stopped); played.at(-1).ok(); assert.equal(lector.current, null);
});

test("escuchar: idioma sin voz en el móvil pero con voz natural", () => {
  const { lector, said, notes } = movil();
  const played = [];
  lector.player = { play: (id) => played.push(id), stop() {} };
  lector.cloud = true; lector.start("mr", "x");
  assert.equal(notes.at(-1), true); assert.equal(said.length, 0);
  lector.push(1, "a", ""); lector.push(2, "b", "id2");
  assert.equal(said.length, 0); assert.deepEqual(played, ["id2"]);
});

test("escuchar: guarda 5 s antes de hablar y luego lee seguido", (ctx) => {
  ctx.mock.timers.enable({ apis: ["setTimeout"] });
  const { lector, texts } = movil();
  const got = [], played = [];
  lector.player = { prepare: (id) => got.push(id), play: (id, rate, ok) => played.push({ id, ok }), stop() {} };
  lector.buffer = Lector.COLCHON; lector.cloud = true; lector.on = true; lector.lang = "es";
  lector.push(1, "uno", "a"); ctx.mock.timers.tick(3000); lector.push(2, "dos", "b");
  assert.equal(played.length, 0); assert.deepEqual(got, ["a", "b"]);   // descargados mientras espera
  ctx.mock.timers.tick(2000); assert.equal(played.length, 1);
  played[0].ok(); assert.equal(played.length, 2);                      // la segunda, sin pausa
  played[1].ok(); ctx.mock.timers.tick(3000);
  lector.push(3, "tres", "c"); assert.equal(played.length, 3);         // ya en marcha: sin otra espera
  played[2].ok(); ctx.mock.timers.tick(Lector.REPOSO);
  lector.push(4, "cuatro", "d"); assert.equal(played.length, 3);       // tras un silencio largo, vuelve a guardar
  ctx.mock.timers.tick(5000); assert.equal(played.length, 4);
  lector.push(5, "cinco", "e"); lector.stop(); ctx.mock.timers.tick(20000);
  assert.equal(played.length, 4); assert.equal(texts().length, 0);
});
