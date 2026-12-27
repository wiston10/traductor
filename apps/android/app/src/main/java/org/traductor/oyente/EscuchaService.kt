package org.traductor.oyente

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat

/** Mientras se escucha: Android no cierra la app ni duerme la Wi-Fi con la pantalla apagada. */
class EscuchaService : Service() {
    private var cpu: PowerManager.WakeLock? = null
    private var wifi: WifiManager.WifiLock? = null

    override fun onBind(i: Intent?): IBinder? = null

    @SuppressLint("WakelockTimeout")
    override fun onStartCommand(i: Intent?, flags: Int, id: Int): Int {
        if (i?.action == PARAR) { alParar?.invoke(); stopSelf(); return START_NOT_STICKY }
        ServiceCompat.startForeground(this, 1, aviso(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
        if (cpu == null) {
            cpu = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "traductor:escucha")
                .apply { setReferenceCounted(false); acquire(4 * 60 * 60 * 1000L) }        // como mucho 4 horas
            @Suppress("DEPRECATION")
            wifi = applicationContext.getSystemService(WifiManager::class.java)
                ?.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "traductor:escucha")?.apply { setReferenceCounted(false); acquire() }
        }
        return START_NOT_STICKY
    }

    private fun aviso(): Notification {
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel("escucha", getString(R.string.escuchando), NotificationManager.IMPORTANCE_LOW))
        val f = PendingIntent.FLAG_IMMUTABLE
        val abrir = PendingIntent.getActivity(this, 0, Intent(this, SalaActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), f)
        val parar = PendingIntent.getService(this, 1, Intent(this, EscuchaService::class.java).setAction(PARAR), f)
        return NotificationCompat.Builder(this, "escucha").setSmallIcon(R.drawable.ic_onda).setColor(getColor(R.color.turquesa))
            .setContentTitle(getString(R.string.escuchando)).setContentIntent(abrir).setOngoing(true)
            .setCategory(NotificationCompat.CATEGORY_TRANSPORT).setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .addAction(0, getString(R.string.parar), parar).build()
    }

    override fun onTaskRemoved(i: Intent?) = stopSelf()
    override fun onDestroy() { cpu?.release(); wifi?.release(); super.onDestroy() }

    companion object {
        const val PARAR = "parar"
        var alParar: (() -> Unit)? = null
    }
}
