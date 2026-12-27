package org.traductor.oyente

import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.view.View
import android.widget.EditText
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.google.zxing.integration.android.IntentIntegrator
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions

/** Entrar en una sala: con el QR, con la última o escribiendo la dirección. */
class InicioActivity : ComponentActivity() {
    private val memoria by lazy { getSharedPreferences("sala", MODE_PRIVATE) }
    private lateinit var aviso: TextView

    private val escaner = registerForActivityResult(ScanContract()) { r ->
        val texto = r.contents
        if (texto != null) abrir(Direccion.sala(texto), R.string.qr_malo)
        else if (r.originalIntent?.hasExtra("MISSING_CAMERA_PERMISSION") == true) avisar(R.string.sin_camara)
    }

    override fun onCreate(estado: Bundle?) {
        enableEdgeToEdge(SystemBarStyle.dark(Color.TRANSPARENT), SystemBarStyle.dark(Color.TRANSPARENT))
        super.onCreate(estado)
        setContentView(R.layout.inicio)
        aviso = findViewById(R.id.aviso)
        val raiz = findViewById<View>(R.id.raiz)
        ViewCompat.setOnApplyWindowInsetsListener(raiz) { v, i ->
            val b = i.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            v.setPadding(b.left, b.top, b.right, b.bottom)
            WindowInsetsCompat.CONSUMED
        }
        findViewById<View>(R.id.escanear).setOnClickListener {
            escaner.launch(ScanOptions().setDesiredBarcodeFormats(IntentIntegrator.QR_CODE).setBeepEnabled(false)
                .setOrientationLocked(true).setPrompt(getString(R.string.apunta)))
        }
        findViewById<View>(R.id.ultima).setOnClickListener { abrir(memoria.getString("url", null), R.string.qr_malo) }
        findViewById<View>(R.id.escribir).setOnClickListener {
            val f = findViewById<View>(R.id.manual)
            val ver = f.visibility != View.VISIBLE
            f.visibility = if (ver) View.VISIBLE else View.GONE
            botones()
            if (ver) findViewById<View>(R.id.direccion).requestFocus()
        }
        findViewById<View>(R.id.entrar).setOnClickListener {
            val dir = findViewById<EditText>(R.id.direccion).text.toString()
            abrir(Direccion.sala(dir, findViewById<EditText>(R.id.pin).text.toString()), R.string.direccion_mala)
        }
        findViewById<EditText>(R.id.pin).setOnEditorActionListener { _, _, _ -> findViewById<View>(R.id.entrar).performClick() }
        if (intent.getBooleanExtra(FALLO, false)) avisar(R.string.sin_sala)
    }

    override fun onNewIntent(nuevo: Intent) {
        super.onNewIntent(nuevo)
        if (nuevo.getBooleanExtra(FALLO, false)) avisar(R.string.sin_sala)
    }

    override fun onResume() {
        super.onResume()
        botones()
    }

    /** Al escribir la dirección, lo demás deja sitio al teclado. */
    private fun botones() {
        val escribiendo = findViewById<View>(R.id.manual).visibility == View.VISIBLE
        for (id in listOf(R.id.esfera, R.id.escanear)) findViewById<View>(id).visibility = if (escribiendo) View.GONE else View.VISIBLE
        findViewById<View>(R.id.ultima).visibility = if (!escribiendo && memoria.contains("url")) View.VISIBLE else View.GONE
    }

    private fun avisar(texto: Int) { aviso.setText(texto); aviso.visibility = View.VISIBLE }

    private fun abrir(url: String?, error: Int) {
        if (url == null) { avisar(error); return }
        aviso.visibility = View.GONE
        startActivity(Intent(this, SalaActivity::class.java).putExtra(SalaActivity.URL, url))
    }

    companion object { const val FALLO = "fallo" }
}
