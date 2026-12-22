<?php
/*
 * Puente en el hosting: el Mac publica cada frase (y su traducción) y los móviles
 * la recogen preguntando cada segundo. Solo PHP y archivos: funciona en casi cualquier hosting.
 *
 *   POST api.php?a=push   (solo el Mac, con la cabecera X-Clave)
 *        {"epoch","src","live","pin","lines":[{"seq","text","tr":{"es":…}}]}
 *        → {"ok":true,"langs":{"es":3},"listeners":3}
 *   POST api.php?a=poll   (los móviles)
 *        {"device","lang","rev","epoch","pin"|"token"}
 *        → {"epoch","src","state","rev","reset","lines":[{"seq","text","orig","pending"}],"token"}
 *
 * «Terminar evento» en el Mac manda {"end":true}: aquí se borran las frases y los oyentes.
 * Sin noticias del Mac durante 6 horas, las frases también se borran solas.
 *
 * Los datos se guardan en archivos .php que empiezan por «exit»: aunque el servidor web no lea
 * los .htaccess (Nginx), quien pida uno desde fuera recibe una página vacía.
 *
 * El Mac sigue haciendo todo el trabajo (Whisper y traducción). Aquí no hay modelos.
 */
declare(strict_types=1);

const HISTORY = 200;          // frases guardadas (para quien se reconecta)
const REPLAY_NEW = 6;         // al entrar: las últimas N frases, para tener contexto
const LISTENER_TTL = 30;      // segundos sin preguntar → el móvil ya no cuenta como oyente
const LIVE_TTL = 20;          // segundos sin noticias del Mac → «esperando»
const TOKEN_HOURS = 6;
const PIN_TRIES = 8;          // intentos fallidos por dirección cada 5 minutos
const PIN_TRIES_TOTAL = 200;  // y entre todas las direcciones
const KEEP_HOURS = 6;         // sin noticias del Mac tanto tiempo: se borran las frases
const GUARD = "<?php http_response_code(404); exit; ?>\n";
const MAX_BODY = 1048576;

header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');

function out(int $code, array $data): void {
    http_response_code($code);
    echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

$configFile = __DIR__ . '/config.php';
if (!is_file($configFile)) {
    out(500, ['error' => 'config', 'text' => 'Falta config.php (copia config.ejemplo.php y pon la clave)']);
}
require $configFile;
if (!defined('PUENTE_CLAVE') || strlen(PUENTE_CLAVE) < 24 || PUENTE_CLAVE === 'CAMBIA-ESTA-CLAVE-POR-UNA-LARGA-Y-SECRETA') {
    out(500, ['error' => 'config', 'text' => 'Pon en config.php una clave propia de al menos 24 caracteres']);
}
$DATA = defined('PUENTE_DATOS') ? PUENTE_DATOS : __DIR__ . '/datos';

if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') {
    out(405, ['error' => 'method']);
}
$raw = file_get_contents('php://input', false, null, 0, MAX_BODY + 1);
if ($raw === false || strlen($raw) > MAX_BODY) {
    out(413, ['error' => 'size']);
}
$body = json_decode($raw, true);
if (!is_array($body)) {
    out(400, ['error' => 'bad']);
}

// Hasta diciembre de 2026 los datos eran .json, que Nginx puede servir a cualquiera: se borran
foreach (['lineas', 'oyentes', 'intentos'] as $old) {
    if (is_file("$DATA/$old.json")) {
        @unlink("$DATA/$old.json");
    }
}

/** Lee y, si $fn devuelve algo, reescribe un JSON con bloqueo (varios móviles a la vez). */
function locked(string $path, callable $fn, bool $write = true) {
    $dir = dirname($path);
    if (!is_dir($dir) && !mkdir($dir, 0700, true) && !is_dir($dir)) {
        out(500, ['error' => 'storage', 'text' => 'No se puede crear la carpeta de datos']);
    }
    $f = fopen($path, $write ? 'c+' : (is_file($path) ? 'r' : 'c+'));
    if (!$f) {
        out(500, ['error' => 'storage']);
    }
    flock($f, $write ? LOCK_EX : LOCK_SH);
    $txt = (string)stream_get_contents($f);
    if (strncmp($txt, GUARD, strlen(GUARD)) === 0) {
        $txt = substr($txt, strlen(GUARD));
    }
    $data = $txt ? json_decode($txt, true) : null;
    if (!is_array($data)) {
        $data = [];
    }
    [$new, $result] = $fn($data);
    if ($write && $new !== null) {
        ftruncate($f, 0);
        rewind($f);
        fwrite($f, GUARD . json_encode($new, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_HEX_TAG));
        fflush($f);
    }
    flock($f, LOCK_UN);
    fclose($f);
    return $result;
}

// Con la clave: aunque alguien leyera los datos, no podría probar los 10 000 PIN posibles
function pin_hash(string $pin): string { return hash_hmac('sha256', 'pin:' . $pin, PUENTE_CLAVE); }

// Ligado también al evento: al terminarlo, los pases viejos dejan de valer aunque el PIN sea fijo
function pin_tag(string $pinHash): string {
    global $EPOCH;
    return substr(hash_hmac('sha256', "pase:$pinHash:$EPOCH", PUENTE_CLAVE), 0, 8);
}

function make_token(string $pinHash): string {
    $body = (time() + TOKEN_HOURS * 3600) . '.' . pin_tag($pinHash);
    return $body . '.' . substr(hash_hmac('sha256', $body, PUENTE_CLAVE), 0, 32);
}

function token_ok(string $token, string $pinHash): bool {
    $parts = explode('.', $token);
    if (count($parts) !== 3 || $pinHash === '') {
        return false;
    }
    [$exp, $tag, $sig] = $parts;
    $good = substr(hash_hmac('sha256', "$exp.$tag", PUENTE_CLAVE), 0, 32);
    return hash_equals($good, $sig) && hash_equals(pin_tag($pinHash), $tag) && ctype_digit($exp) && (int)$exp > time();
}

function valid_lang($l): bool { return is_string($l) && preg_match('/^[a-z]{2,3}$/', $l) === 1; }

$action = $_GET['a'] ?? '';
$EPOCH = '';

// ---------------------------------------------------------------- el Mac publica
if ($action === 'push') {
    $key = $_SERVER['HTTP_X_CLAVE'] ?? '';
    if (!is_string($key) || !hash_equals(PUENTE_CLAVE, $key)) {
        out(403, ['error' => 'clave']);
    }
    $epoch = (string)($body['epoch'] ?? '');
    $src = (string)($body['src'] ?? '');
    if (!preg_match('/^[A-Za-z0-9]{4,40}$/', $epoch) || !valid_lang($src)) {
        out(400, ['error' => 'bad']);
    }
    if (!empty($body['end'])) {                          // «Terminar evento»: no queda nada
        locked("$DATA/lineas.php", fn(array $st) => [['ended' => (string)($st['epoch'] ?? '')], null]);
        locked("$DATA/oyentes.php", fn(array $d) => [[], null]);
    }
    locked("$DATA/lineas.php", function (array $st) use ($body, $epoch, $src) {
        if (($st['epoch'] ?? '') !== $epoch) {           // arranque nuevo del Mac: sala nueva
            $st = ['epoch' => $epoch, 'rev' => 0, 'lines' => [],
                   'ended' => (string)($st['ended'] ?? '')];
        }
        $st['src'] = $src;
        $st['live'] = !empty($body['live']);
        $st['seen'] = time();
        if (isset($body['pin']) && preg_match('/^[0-9]{1,12}$/', (string)$body['pin'])) {
            $st['pin_hash'] = pin_hash((string)$body['pin']);
        }
        $byseq = [];
        foreach ($st['lines'] as $i => $ln) {
            $byseq[$ln['seq']] = $i;
        }
        foreach (array_slice((array)($body['lines'] ?? []), 0, 500) as $ln) {
            if (!is_array($ln) || !isset($ln['seq']) || !is_int($ln['seq'])) {
                continue;
            }
            $tr = [];
            foreach ((array)($ln['tr'] ?? []) as $k => $v) {
                if (valid_lang($k) && is_string($v)) {
                    $tr[$k] = mb_substr($v, 0, 2000);
                }
            }
            $fail = array_values(array_filter((array)($ln['fail'] ?? []), fn($l) => $l === '*' || valid_lang($l)));
            $st['rev']++;
            $seq = $ln['seq'];
            if (isset($byseq[$seq])) {
                $old = &$st['lines'][$byseq[$seq]];
                $old['tr'] = array_merge((array)$old['tr'], $tr);
                if (isset($ln['text']) && is_string($ln['text'])) {
                    $old['text'] = mb_substr($ln['text'], 0, 2000);
                }
                $old['fail'] = $fail;
                $old['rev'] = $st['rev'];
                unset($old);
            } else {
                $st['lines'][] = ['seq' => $seq, 'text' => mb_substr((string)($ln['text'] ?? ''), 0, 2000),
                                  'tr' => (object)$tr, 'fail' => $fail, 'rev' => $st['rev']];
                $byseq[$seq] = count($st['lines']) - 1;
            }
        }
        usort($st['lines'], fn($a, $b) => $a['seq'] <=> $b['seq']);
        $st['lines'] = array_slice($st['lines'], -HISTORY);
        foreach ($st['lines'] as &$ln) {               // que «tr» siga siendo un objeto en el JSON
            $ln['tr'] = (object)$ln['tr'];
        }
        unset($ln);
        return [$st, null];
    });
    $now = time();
    $who = locked("$DATA/oyentes.php", fn(array $d) => [null, $d], false);
    $langs = [];
    $n = 0;
    foreach ($who as $dev => $info) {
        if (is_array($info) && $now - (int)($info[1] ?? 0) <= LISTENER_TTL) {
            $langs[$info[0]] = ($langs[$info[0]] ?? 0) + 1;
            $n++;
        }
    }
    ksort($langs);
    out(200, ['ok' => true, 'langs' => (object)$langs, 'listeners' => $n]);
}

// ---------------------------------------------------------------- los móviles preguntan
if ($action === 'poll') {
    $device = (string)($body['device'] ?? '');
    $lang = (string)($body['lang'] ?? 'es');
    if (!preg_match('/^[A-Za-z0-9_-]{8,64}$/', $device) || !valid_lang($lang)) {
        out(400, ['error' => 'bad']);
    }
    $st = locked("$DATA/lineas.php", fn(array $d) => [null, $d], false);
    if (isset($st['seen']) && time() - (int)$st['seen'] > KEEP_HOURS * 3600) {
        $st = locked("$DATA/lineas.php", function (array $d) {     // evento olvidado: fuera las frases
            $old = isset($d['seen']) && time() - (int)$d['seen'] > KEEP_HOURS * 3600;
            $new = $old ? ['ended' => (string)($d['epoch'] ?? '')] : $d;
            return [$new, $new];
        });
    }
    $EPOCH = (string)($st['epoch'] ?? '');
    $mine = (string)($body['epoch'] ?? '');
    if ($mine !== '' && $mine !== $EPOCH && $mine === ($st['ended'] ?? '')) {
        out(200, ['state' => 'ended', 'lines' => []]);
    }
    $pinHash = (string)($st['pin_hash'] ?? '');
    $ip = $_SERVER['REMOTE_ADDR'] ?? '?';
    $token = (string)($body['token'] ?? '');
    $authed = $token !== '' && token_ok($token, $pinHash);
    if (!$authed) {
        $pin = trim((string)($body['pin'] ?? ''));
        $verdict = locked("$DATA/intentos.php", function (array $fails) use ($ip, $pin, $pinHash) {
            $now = time();
            foreach ($fails as $k => $times) {           // limpieza: solo los últimos 5 minutos
                $fails[$k] = array_values(array_filter((array)$times, fn($t) => $now - (int)$t < 300));
                if (!$fails[$k]) {
                    unset($fails[$k]);
                }
            }
            $mine = $fails[$ip] ?? [];
            if (count($mine) >= PIN_TRIES || array_sum(array_map('count', $fails)) >= PIN_TRIES_TOTAL) {
                return [$fails, 'wait'];
            }
            if ($pinHash !== '' && $pin !== '' && hash_equals($pinHash, pin_hash($pin))) {
                unset($fails[$ip]);
                return [$fails, 'ok'];
            }
            if ($pinHash === '') {
                return [$fails, 'nosala'];               // el Mac aún no ha arrancado: no cuenta como fallo
            }
            if ($pin !== '') {
                $mine[] = $now;
                $fails[$ip] = $mine;
            }
            return [$fails, 'pin'];
        });
        if ($verdict === 'nosala') {
            out(200, ['state' => 'waiting', 'lines' => [], 'rev' => 0, 'epoch' => '', 'nosala' => true]);
        }
        if ($verdict !== 'ok') {
            out(403, ['error' => $verdict]);
        }
        $token = make_token($pinHash);
    }

    $now = time();
    locked("$DATA/oyentes.php", function (array $who) use ($device, $lang, $now) {
        $who[$device] = [$lang, $now];
        foreach ($who as $d => $info) {
            if (!is_array($info) || $now - (int)($info[1] ?? 0) > LISTENER_TTL) {
                unset($who[$d]);
            }
        }
        if (count($who) > 2000) {
            $who = array_slice($who, -2000, null, true);
        }
        return [$who, null];
    });

    $src = (string)($st['src'] ?? 'de');
    $epoch = (string)($st['epoch'] ?? '');
    $rev = (int)($body['rev'] ?? 0);
    $reset = ($body['epoch'] ?? '') !== $epoch || $rev <= 0;
    $lines = (array)($st['lines'] ?? []);
    $send = $reset ? array_slice($lines, -REPLAY_NEW) : array_filter($lines, fn($ln) => (int)$ln['rev'] > $rev);
    $outLines = [];
    foreach ($send as $ln) {
        $tr = (array)($ln['tr'] ?? []);
        $text = $lang === $src ? $ln['text'] : ($tr[$lang] ?? null);
        // Sin traducción posible: el original, marcado. Nunca «…» para siempre.
        $fail = (array)($ln['fail'] ?? []);
        $failed = $text === null && (in_array('*', $fail, true) || in_array($lang, $fail, true));
        $outLines[] = ['seq' => $ln['seq'], 'text' => $failed ? $ln['text'] : ($text ?? ''), 'orig' => $ln['text'],
                       'pending' => $text === null && !$failed, 'failed' => $failed];
    }
    $live = !empty($st['live']) && ($now - (int)($st['seen'] ?? 0)) <= LIVE_TTL;
    out(200, ['epoch' => $epoch, 'src' => $src, 'state' => $live ? 'live' : 'waiting',
              'rev' => (int)($st['rev'] ?? 0), 'reset' => $reset, 'lines' => $outLines, 'token' => $token]);
}

out(404, ['error' => 'action']);
