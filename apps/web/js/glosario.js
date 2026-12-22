/*
 * Glosario: términos que siempre se traducen igual. Sin acceso a la página: se prueba con Node.
 * La misma lógica está en el servidor (apps/whisper-server/translate.py, clase Glossary).
 */
(() => {
  "use strict";
  const Apuntador = (globalThis.Apuntador = globalThis.Apuntador || {});

  const norm = (s) => s.toLowerCase().replace(/\s+/g, " ").trim();
  // «Christmas Eve» no es Eva: palabras que no se tocan según lo que haya justo delante
  const NOT_AFTER = { eve: /(?:christmas|new year['’]?s)\s+$/i };

  // «Pont» (Ponto) no es «pont» (puente). TODO EN MAYÚSCULAS se admite solo en palabras largas.
  function sameCase(term, found) {
    const a = term.replace(/\s+/g, ""), b = found.replace(/\s+/g, "");
    return a === b || (b.length > 4 && b === b.toUpperCase());
  }

  /** Texto de Ajustes → { "de>es": { "Pfarrei": "parroquia" } } */
  function parse(text) {
    const out = {};
    let pair = "de>es";
    for (const raw of String(text).split("\n")) {
      const line = raw.trim();
      const head = line.match(/^\[\s*([a-z]{2,3})\s*>\s*([a-z]{2,3})\s*\]$/i);
      if (head) { pair = `${head[1]}>${head[2]}`.toLowerCase(); continue; }
      if (!line || line.startsWith("#")) continue;
      const i = line.indexOf("=");
      const k = line.slice(0, i).trim(), v = line.slice(i + 1).trim();
      if (i > 0 && k && v) (out[pair] = out[pair] || {})[k] = v;
    }
    return out;
  }

  /** Cambia los términos de UNA pareja y deja intacto lo demás (comentarios y otras secciones). */
  function replacePair(text, pair, terms) {
    const lines = String(text).split("\n");
    const isHead = (l) => /^\s*\[\s*[a-z]{2,3}\s*>\s*[a-z]{2,3}\s*\]\s*$/i.test(l);
    const headOf = (l) => l.replace(/[\s[\]]/g, "").toLowerCase();
    const body = terms.map(([k, v]) => `${k} = ${v}`);
    const kept = [];
    let current = "de>es", placed = false;
    for (const l of lines) {
      if (isHead(l)) {
        current = headOf(l);
        kept.push(l);
        if (current === pair && !placed) { kept.push(...body); placed = true; }
        continue;
      }
      const term = l.trim() && !l.trim().startsWith("#") && l.includes("=");
      if (current === pair && term) continue;          // se vuelve a escribir desde la tabla
      kept.push(l);
    }
    if (!placed && body.length) {
      if (kept.length && kept[kept.length - 1].trim()) kept.push("");
      kept.push(`[${pair}]`, ...body);
    }
    return kept.join("\n");
  }

  /** Prepara la sustitución con UNA sola expresión regular (rápido con miles de términos). */
  function compile(builtin, mine) {
    const entries = new Map();
    for (const [k, v] of Object.entries(builtin || {})) entries.set(norm(k), { term: k, value: v, mine: false });
    for (const [k, v] of Object.entries(mine || {})) entries.set(norm(k), { term: k, value: v, mine: true });
    const keys = [...entries.values()].map((e) => e.term).sort((x, y) => y.length - x.length)
      .map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s+"));
    if (!keys.length) return (text) => text;
    const re = new RegExp(`(?<![\\p{L}\\p{N}_])(?:${keys.join("|")})(?![\\p{L}\\p{N}_])`, "giu");
    return (text) => text.replace(re, (found, offset, whole) => {
      const e = entries.get(norm(found));
      if (!e) return found;
      if (e.mine) return e.value;
      const before = NOT_AFTER[norm(found)];
      if (!sameCase(e.term, found) || (before && before.test(whole.slice(0, offset)))) return found;
      return e.value;
    });
  }

  Apuntador.glosario = { parse, replacePair, compile };
})();
