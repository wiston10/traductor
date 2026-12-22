/*
 * Conexión de la página con el servidor de este ordenador.
 *
 * Si se corta, se reconecta sola y NO se pierde el audio: se guardan hasta 15 s mientras vuelve
 * y se envían en orden. El servidor reconoce a la página (client) y sigue donde estaba.
 * Sin acceso a la página: se prueba con Node y un WebSocket simulado.
 */
(() => {
  "use strict";
  const Apuntador = (globalThis.Apuntador = globalThis.Apuntador || {});

  const BYTES_PER_S = 32000;                       // PCM 16 bits, 16 kHz, mono
  const DELAYS = [500, 1000, 2000, 4000];          // después, cada 4 s hasta que se pulse «Parar»
  const SILENT_MS = 15000;                         // el servidor late cada 5 s: tanto silencio es un corte
  const CONNECT_MS = 4000;

  /** Audio en espera. Si no cabe, se pierde lo más antiguo (y se cuenta). */
  class AudioQueue {
    constructor(seconds = 15) { this.max = seconds * BYTES_PER_S; this.parts = []; this.bytes = 0; this.lostBytes = 0; }
    push(buf) {
      this.parts.push(buf); this.bytes += buf.byteLength;
      while (this.bytes > this.max) { const old = this.parts.shift(); this.bytes -= old.byteLength; this.lostBytes += old.byteLength; }
    }
    drain(send) { while (this.parts.length) { const b = this.parts.shift(); this.bytes -= b.byteLength; send(b); } }
    /** Segundos perdidos desde la última vez que se preguntó. */
    takeLost() { const s = this.lostBytes / BYTES_PER_S; this.lostBytes = 0; return s; }
  }

  class ServerLink {
    /**
     * url        ws://…
     * hello()    mensaje de configuración que se manda al conectar (cada vez)
     * onMessage(m), onDown() al cortarse, onUp(segundosPerdidos) al volver
     */
    constructor({ url, hello, onMessage, onDown, onUp, WebSocketImpl, queueSeconds = 15 }) {
      Object.assign(this, { url, hello, onMessage, onDown, onUp });
      this.WS = WebSocketImpl || WebSocket;
      this.queue = new AudioQueue(queueSeconds);
      this.ws = null; this.up = false; this.closed = false; this.paused = false;
      this.tries = 0; this.timer = null; this.watch = null; this.lastHeard = 0;
    }

    /** Primera conexión: si falla, se dice (el servidor no está arrancado). */
    async open() {
      await this._connect();
      this.watch = setInterval(() => {
        if (this.up && Date.now() - this.lastHeard > SILENT_MS) this._down();
      }, 1000);
    }

    _connect() {
      return new Promise((resolve, reject) => {
        const ws = new this.WS(this.url);
        ws.binaryType = "arraybuffer";
        this.ws = ws;
        let settled = false;
        const fail = (why) => {
          if (settled) return;
          settled = true; clearTimeout(t);
          ws.onopen = ws.onclose = ws.onerror = ws.onmessage = null;
          try { ws.close(); } catch { /* ya estaba cerrado */ }
          reject(new Error(why));
        };
        const t = setTimeout(() => fail("tiempo de espera agotado"), CONNECT_MS);
        ws.onerror = () => fail("no responde");
        ws.onclose = () => fail("se cerró al conectar");
        ws.onopen = () => {
          if (this.closed) { fail("cancelado"); return; }
          settled = true; clearTimeout(t);
          this.up = true; this.tries = 0; this.lastHeard = Date.now();
          ws.onerror = null;
          ws.onclose = () => { if (this.ws === ws) this._down(); };
          ws.onmessage = (e) => {
            this.lastHeard = Date.now();
            let m; try { m = JSON.parse(e.data); } catch { return; }
            this.onMessage(m);
          };
          this.send(this.hello());                 // primero quién soy; después, el audio que esperaba
          if (!this.paused) this.queue.drain((b) => ws.send(b));
          resolve();
        };
      });
    }

    _down() {
      const ws = this.ws;
      this.ws = null; this.up = false;
      if (ws) { ws.onclose = ws.onmessage = null; try { ws.close(); } catch { /* ya estaba cerrado */ } }
      if (this.closed) return;
      if (this.onDown) this.onDown();
      this._retry();
    }

    _retry() {
      clearTimeout(this.timer);
      const wait = DELAYS[Math.min(this.tries++, DELAYS.length - 1)];
      this.timer = setTimeout(() => {
        if (this.closed) return;
        this._connect().then(() => { if (this.onUp) this.onUp(this.queue.takeLost()); },
          () => { if (!this.closed) this._retry(); });
      }, wait);
    }

    get connected() { return this.up && Boolean(this.ws) && this.ws.readyState === 1; }

    send(msg) { if (this.connected) this.ws.send(JSON.stringify(msg)); }

    sendAudio(buf) {
      if (this.paused) return;                     // otra página está transmitiendo
      if (this.connected && this.ws.bufferedAmount < this.queue.max) this.ws.send(buf);
      else this.queue.push(buf);
    }

    /** Cierra del todo. Con `flush`, espera (como mucho `ms`) a que el servidor entregue lo que falta. */
    close({ flush = false, ms = 15000 } = {}) {
      this.closed = true;
      clearTimeout(this.timer); clearInterval(this.watch);
      const ws = this.ws;
      if (!ws) return Promise.resolve(false);
      return new Promise((resolve) => {
        const done = (ok) => {
          clearTimeout(t);
          if (this.ws !== ws) return;
          this.ws = null; this.up = false;
          ws.onclose = ws.onmessage = null;
          try { ws.close(); } catch { /* ya estaba cerrado */ }
          resolve(ok);
        };
        const t = setTimeout(() => done(false), flush && this.connected ? ms : 0);
        if (!flush || !this.connected) { done(false); return; }
        const receive = ws.onmessage;
        ws.onclose = () => done(false);
        ws.onmessage = (e) => {
          if (receive) receive(e);
          try { if (JSON.parse(e.data).type === "flushed") done(true); } catch { /* no es para nosotros */ }
        };
        this.send({ type: "flush" });
      });
    }
  }

  Apuntador.AudioQueue = AudioQueue;
  Apuntador.ServerLink = ServerLink;
})();
