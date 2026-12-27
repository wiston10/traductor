package org.traductor.oyente

import android.content.Context
import android.os.Bundle
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

/** Las voces del propio móvil. La WebView de Android no las ofrece a las páginas: res/raw/voz.js las conecta. */
class VozMovil(contexto: Context, private val js: (String) -> Unit) {
    @Volatile private var lista = "[]"
    private var listo = false
    private val tts: TextToSpeech = TextToSpeech(contexto.applicationContext) { r -> if (r == TextToSpeech.SUCCESS) preparar() }

    private fun preparar() {
        listo = true
        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String) {}
            override fun onDone(id: String) = avisar(id, "end")
            @Deprecated("Android antiguo") override fun onError(id: String) = avisar(id, "error")
            override fun onError(id: String, codigo: Int) = avisar(id, "error")
        })
        val defecto = runCatching { tts.defaultVoice?.name }.getOrNull()
        val todas = JSONArray()
        runCatching { tts.voices }.getOrNull().orEmpty()
            .filter { "notInstalled" !in it.features.orEmpty() }
            .sortedBy { it.name }
            .forEach { v ->
                todas.put(JSONObject().put("name", "Android").put("voiceURI", v.name).put("lang", v.locale.toLanguageTag())
                    .put("localService", !v.isNetworkConnectionRequired).put("default", v.name == defecto))
            }
        lista = todas.toString()
        js("window.__vocesListas&&window.__vocesListas()")
    }

    private fun avisar(id: String, que: String) = js("window.__vozFin&&window.__vozFin(${id.toIntOrNull() ?: 0},'$que')")

    fun voces() = lista

    fun decir(id: Int, texto: String, nombre: String, idioma: String, ritmo: Float, volumen: Float) {
        if (!listo) { avisar("$id", "error"); return }
        val v = runCatching { tts.voices }.getOrNull()?.firstOrNull { it.name == nombre }
        if (v != null) tts.voice = v else tts.language = Locale.forLanguageTag(idioma)
        tts.setSpeechRate(ritmo)
        val extra = Bundle().apply { putFloat(TextToSpeech.Engine.KEY_PARAM_VOLUME, volumen) }
        if (tts.speak(texto, TextToSpeech.QUEUE_ADD, extra, "$id") != TextToSpeech.SUCCESS) avisar("$id", "error")
    }

    fun callar() { if (listo) tts.stop() }
    fun cerrar() { runCatching { tts.stop(); tts.shutdown() } }
}
