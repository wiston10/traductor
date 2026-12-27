package org.traductor.oyente

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class DireccionTest {
    @Test fun `el QR de la sala y el del hosting`() {
        assertEquals("http://192.168.1.20:8765/oyente?pin=4321", Direccion.sala(" http://192.168.1.20:8765/oyente?pin=4321 "))
        assertEquals("https://iglesia.ch/traductor/?pin=123456", Direccion.sala("https://iglesia.ch/traductor/?pin=123456"))
    }

    @Test fun `escrita a mano`() {
        assertEquals("http://10.0.0.5:8765/oyente?pin=4321", Direccion.sala("10.0.0.5", "4321"))
        assertEquals("http://mac.local:9000/oyente", Direccion.sala("mac.local:9000/oyente"))
        assertNull(Direccion.sala("10.0.0.5", "abc"))
    }

    @Test fun `nada que no sea una sala`() {
        for (malo in listOf("", "hola que tal", "https://example.com", "http://example.com/oyente?pin=4321", "http://192.168.1.20/otra",
            "javascript:alert(1)", "file:///etc/hosts", "http://8.8.8.8/oyente?pin=4321", "http://a@192.168.1.2/oyente", "WIFI:S:Casa;P:clave;;"))
            assertNull(malo, Direccion.sala(malo))
    }

    @Test fun `la última sala se guarda sin PIN`() = assertEquals("http://10.0.0.5:8765/oyente", Direccion.sinPin("http://10.0.0.5:8765/oyente?pin=1"))
}
