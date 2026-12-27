package org.traductor.oyente

import java.net.URI

/** Lo que trae el QR o lo que se escribe a mano: solo salas, nunca una web cualquiera. */
object Direccion {
    /** La dirección lista para abrir, o null si no es de una sala. */
    fun sala(texto: String, pin: String = ""): String? {
        val t = texto.trim()
        if (t.isEmpty() || t.any { it.isWhitespace() }) return null
        val uri = runCatching { URI(if ("://" in t) t else "http://$t") }.getOrNull() ?: return null
        val host = uri.host ?: return null
        if (uri.userInfo != null) return null
        val aMano = "://" !in t
        val ruta = uri.path.orEmpty().let { if (aMano && it in setOf("", "/")) "/oyente" else it }
        val clave = pin.trim().ifEmpty { Regex("(?:^|&)pin=([0-9]{4,8})(?:&|$)").find(uri.query.orEmpty())?.groupValues?.get(1).orEmpty() }
        if (clave.isNotEmpty() && !Regex("[0-9]{4,8}").matches(clave)) return null
        val puerto = if (uri.port > 0) uri.port else if (aMano) 8765 else -1
        when (uri.scheme) {
            "http" -> if (!local(host) || ruta != "/oyente") return null     // sin cifrar, solo en la misma red
            "https" -> if (clave.isEmpty()) return null                        // el hosting: el QR siempre lleva PIN
            else -> return null
        }
        return "${uri.scheme}://$host${if (puerto > 0) ":$puerto" else ""}$ruta${if (clave.isEmpty()) "" else "?pin=$clave"}"
    }

    fun sinPin(url: String) = url.substringBefore('?')

    /** ¿Es un aparato de la misma red? */
    fun local(host: String): Boolean {
        if (host.endsWith(".local")) return true
        val n = host.split('.').map { it.toIntOrNull() ?: return false }
        if (n.size != 4 || n.any { it !in 0..255 }) return false
        return n[0] == 10 || (n[0] == 172 && n[1] in 16..31) || (n[0] == 192 && n[1] == 168) || (n[0] == 169 && n[1] == 254)
    }
}
