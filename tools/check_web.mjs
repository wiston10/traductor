// Comprueba que el JavaScript de las páginas no tiene errores de sintaxis (sin navegador).
// Uso: node tools/check_web.mjs
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

const dirs = ["../apps/web/", "../apps/puente/"].map((d) => new URL(d, import.meta.url).pathname);
let bad = 0;
for (const [dir, file] of dirs.flatMap((d) => readdirSync(d).filter((f) => f.endsWith(".html")).map((f) => [d, f]))) {
  const html = readFileSync(join(dir, file), "utf8");
  const scripts = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
  scripts.forEach((code, i) => {
    try { new Function(code); }
    catch (e) { bad++; console.error(`FALLA ${file} (script ${i + 1}): ${e.message}`); }
  });
  // Lección de Barnaba: una política de seguridad bloquea onclick="…" en el HTML (botones muertos)
  const inline = html.match(/\son(click|change|input|submit)=/gi);
  if (inline) { bad++; console.error(`FALLA ${file}: ${inline.length} manejadores en el HTML (usar addEventListener)`); }
  if (!bad) console.log(`OK    ${dir.split("/").filter(Boolean).pop()}/${file} (${scripts.length} script)`);
}
const js = new URL("../apps/web/js/", import.meta.url).pathname;
for (const file of readdirSync(js).filter((f) => f.endsWith(".js"))) {
  try { new Function(readFileSync(join(js, file), "utf8")); console.log(`OK    js/${file}`); }
  catch (e) { bad++; console.error(`FALLA js/${file}: ${e.message}`); }
}
process.exit(bad ? 1 : 0);
