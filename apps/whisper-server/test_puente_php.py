#!/usr/bin/env python3
"""El puente de verdad: el PHP del hosting arrancado aquí con «php -S». Se salta si no hay PHP."""
import asyncio
import json
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import bridge as B
import rooms as R
import translate as T

PUENTE = Path(__file__).resolve().parents[1] / "puente"
KEY = "clave-de-prueba-" + "k" * 24


class _Hosting:
    def __enter__(self):
        self.dir = Path(tempfile.mkdtemp())
        for name in ("api.php", "index.html"):
            shutil.copy(PUENTE / name, self.dir / name)
        (self.dir / "config.php").write_text(f"<?php\ndefine('PUENTE_CLAVE', '{KEY}');\n")
        (self.dir / "datos").mkdir()
        (self.dir / "datos" / "lineas.json").write_text('{"lines":["resto de la versión anterior"]}')
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}"
        self.proc = subprocess.Popen(["php", "-S", f"127.0.0.1:{port}", "-t", str(self.dir)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), 0.2).close()
                break
            except OSError:
                time.sleep(0.05)
        return self

    def __exit__(self, *_):
        self.proc.terminate()
        self.proc.wait(5)
        shutil.rmtree(self.dir, ignore_errors=True)

    def call(self, action, body, key=""):
        req = urllib.request.Request(f"{self.base}/api.php?a={action}", json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "X-Clave": key})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc)

    def poll(self, lang="es", **extra):
        return self.call("poll", {"device": f"movil-{lang}-0001", "lang": lang, **extra})


def test_puente_php_completo():
    if not shutil.which("php"):
        return "SKIP"
    with _Hosting() as host:
        async def run():
            room = R.Room("de", pin="4821", translator=T.TranslationService(T.FakeBackend()))
            br = B.Bridge(f"{host.base}/api.php", KEY, room)
            room.bridge = br
            room.start()
            call = asyncio.to_thread
            await br.send_once()
            assert br.ok and not (host.dir / "datos" / "lineas.json").exists()
            assert (await call(host.call, "push", {"epoch": "aaaa", "src": "de"}, "otra"))[0] == 403
            code, r = await call(host.poll, "es", pin="4821")
            assert code == 200 and r["token"], r
            token = r["token"]
            await br.send_once()
            assert br.langs == {"es": 1}
            await room.publish_final("Gott liebt <?php echo 1; ?> uns.")
            await room.wait_translations()
            await br.send_once()
            code, r = await call(host.poll, "es", token=token, epoch=r["epoch"], rev=r["rev"])
            assert r["lines"][0]["text"] == "[es] Gott liebt <?php echo 1; ?> uns." and not r["lines"][0]["failed"]
            # Sin traducción posible: el original, marcado
            room.translator = None
            await room.publish_final("Ohne.")
            await br.send_once()
            code, r = await call(host.poll, "es", token=token, epoch=r["epoch"], rev=r["rev"])
            assert (r["lines"][-1]["text"], r["lines"][-1]["failed"], r["lines"][-1]["pending"]) == ("Ohne.", True, False)
            # Los datos no se pueden leer desde fuera, tampoco sin .htaccess
            for name in ("lineas", "oyentes"):
                raw = (host.dir / "datos" / f"{name}.php").read_text()
                assert raw.startswith("<?php http_response_code(404); exit; ?>") and raw.count("<?") == 1
                try:
                    urllib.request.urlopen(f"{host.base}/datos/{name}.php", timeout=5)
                    raise AssertionError("debía ser 404")
                except urllib.error.HTTPError as exc:
                    assert exc.code == 404 and exc.read() == b""
            # Terminar evento: no queda nada, los pases viejos no valen y el móvil lo sabe
            old = room.epoch
            await room.end_event()
            await br.send_once()
            assert "Gott" not in (host.dir / "datos" / "lineas.php").read_text()
            assert (await call(host.poll, "es", token=token, epoch=old))[1]["state"] == "ended"
            assert (await call(host.poll, "es", token=token))[0] == 403
            code, r = await call(host.poll, "es", pin="4821")
            assert code == 200 and r["lines"] == []
            # PIN: 8 fallos y a esperar
            codes = [(await call(host.poll, "it", pin="0000"))[1]["error"] for _ in range(9)]
            assert codes == ["pin"] * 8 + ["wait"], codes
            await room.stop()
            await br.stop()
        asyncio.run(run())


def test_puente_php_olvida_un_evento_abandonado():
    if not shutil.which("php"):
        return "SKIP"
    with _Hosting() as host:
        push = {"epoch": "abcd1234", "src": "de", "pin": "4821", "live": True, "lines": [{"seq": 1, "text": "Eins.", "tr": {}}]}
        assert host.call("push", push, KEY)[0] == 200
        path = host.dir / "datos" / "lineas.php"
        guard, _, data = path.read_text().partition("\n")
        st = json.loads(data)
        st["seen"] -= 7 * 3600
        path.write_text(guard + "\n" + json.dumps(st))
        code, r = host.poll("es", epoch="abcd1234", pin="4821")
        assert r["state"] == "ended" and "Eins" not in path.read_text(), r
