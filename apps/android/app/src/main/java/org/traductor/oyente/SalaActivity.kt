package org.traductor.oyente

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.ViewGroup
import android.webkit.JavascriptInterface
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature

/** La sala: la página que sirve el Mac, que sigue viva y sonando con la pantalla apagada mientras se escucha. */
class SalaActivity : ComponentActivity() {
    private lateinit var web: WebSala
    private lateinit var voz: VozMovil
    private lateinit var origen: String
    private val permiso = registerForActivityResult(ActivityResultContracts.RequestPermission()) { si ->
        // El aviso puesto antes de dar permiso no se ve: se pone otra vez
        if (si && web.escuchando) runCatching { startForegroundService(Intent(this, EscuchaService::class.java)) }
    }

    /** Una WebView que no se duerme al apagar la pantalla mientras se escucha. */
    class WebSala(c: Context) : WebView(c) {
        var escuchando = false
        override fun onWindowVisibilityChanged(v: Int) = super.onWindowVisibilityChanged(if (escuchando) View.VISIBLE else v)
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(estado: Bundle?) {
        enableEdgeToEdge(SystemBarStyle.dark(Color.TRANSPARENT), SystemBarStyle.dark(Color.TRANSPARENT))
        super.onCreate(estado)
        val url = intent.getStringExtra(URL) ?: return finish()
        origen = origenDe(Uri.parse(url))
        web = WebSala(this)
        web.setBackgroundColor(getColor(R.color.fondo))
        val marco = FrameLayout(this).apply {
            setBackgroundColor(getColor(R.color.fondo))
            addView(web, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        }
        ViewCompat.setOnApplyWindowInsetsListener(marco) { v, i ->
            val b = i.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            v.setPadding(b.left, b.top, b.right, b.bottom)
            WindowInsetsCompat.CONSUMED
        }
        setContentView(marco)
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
            allowFileAccess = false
            allowContentAccess = false
        }
        web.setRendererPriorityPolicy(WebView.RENDERER_PRIORITY_IMPORTANT, false)
        voz = VozMovil(this) { js -> web.post { web.evaluateJavascript(js, null) } }
        web.addJavascriptInterface(Puente(), "TraductorApp")
        val guion = resources.openRawResource(R.raw.voz).bufferedReader().use { it.readText() }
        val alPrincipio = WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)
        if (alPrincipio) WebViewCompat.addDocumentStartJavaScript(web, guion, setOf(origen))
        web.webViewClient = object : WebViewClient() {
            // Dentro de la app no se abre nada que no sea la sala
            override fun shouldOverrideUrlLoading(v: WebView, r: WebResourceRequest) = origenDe(r.url) != origen
            override fun onPageStarted(v: WebView, u: String, icono: android.graphics.Bitmap?) {
                if (!alPrincipio) v.evaluateJavascript(guion, null)
            }
            override fun onPageFinished(v: WebView, u: String) {
                if (!fallo) getSharedPreferences("sala", MODE_PRIVATE).edit().putString("url", Direccion.sinPin(url)).apply()
            }
            override fun onReceivedError(v: WebView, r: WebResourceRequest, e: WebResourceError) { if (r.isForMainFrame) sinSala() }
            override fun onReceivedHttpError(v: WebView, r: WebResourceRequest, e: WebResourceResponse) { if (r.isForMainFrame) sinSala() }
            override fun onRenderProcessGone(v: WebView, d: RenderProcessGoneDetail): Boolean { sinSala(); return true }
        }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            // Escuchando, «atrás» deja la app en segundo plano y sigue sonando; si no, vuelve al inicio
            override fun handleOnBackPressed() { if (web.escuchando) moveTaskToBack(true) else finish() }
        })
        EscuchaService.alParar = { runOnUiThread { web.evaluateJavascript(PARAR, null) } }
        web.loadUrl(url)
    }

    private var fallo = false
    private fun sinSala() {
        if (fallo) return
        fallo = true
        startActivity(Intent(this, InicioActivity::class.java).putExtra(InicioActivity.FALLO, true)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        finish()
    }

    override fun onDestroy() {
        if (::web.isInitialized) {
            EscuchaService.alParar = null
            stopService(Intent(this, EscuchaService::class.java))
            voz.cerrar()
            (web.parent as? ViewGroup)?.removeView(web)
            web.destroy()
        }
        super.onDestroy()
    }

    private fun escuchar(si: Boolean) {
        if (web.escuchando == si) return
        web.escuchando = si
        val servicio = Intent(this, EscuchaService::class.java)
        if (!si) { stopService(servicio); return }
        if (Build.VERSION.SDK_INT >= 33) permiso.launch(Manifest.permission.POST_NOTIFICATIONS)
        runCatching { startForegroundService(servicio) }
    }

    /** Lo que la página puede pedirle a la app. Android lo llama desde otro hilo. */
    inner class Puente {
        @JavascriptInterface fun listening(si: Boolean) = runOnUiThread { escuchar(si) }
        @JavascriptInterface fun voices(): String = voz.voces()
        @JavascriptInterface fun speak(id: Int, texto: String, nombre: String, idioma: String, ritmo: Float, volumen: Float) =
            voz.decir(id, texto, nombre, idioma, ritmo, volumen)
        @JavascriptInterface fun cancel() = voz.callar()
    }

    companion object {
        const val URL = "url"
        private const val PARAR = "(()=>{const b=document.getElementById('listenBtn');if(b&&b.getAttribute('aria-pressed')==='true')b.click()})()"
        fun origenDe(u: Uri) = "${u.scheme}://${u.host}${if (u.port > 0) ":${u.port}" else ""}"
    }
}
