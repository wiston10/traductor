// Pruebas de los módulos de la página, sin navegador.  Uso: node --test tools/*.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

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
