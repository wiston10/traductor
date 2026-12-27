-- El icono «Traductor»: dice cómo está y permite abrirlo, encenderlo o apagarlo.
property servicio : "@SERVICIO@"
property pagina : "http://localhost:8765"

on hacer(orden)
	return do shell script "/bin/bash " & quoted form of servicio & " " & orden
end hacer

on abrir()
	do shell script "open -a 'Google Chrome' " & pagina & " || open " & pagina
end abrir

on run
	set ahora to hacer("estado")
	if ahora is "apagado" then
		set r to button returned of (display dialog "El traductor está apagado." buttons {"Cancelar", "Encender"} default button "Encender" cancel button "Cancelar" with title "Traductor")
		hacer("encender")
		repeat 90 times
			if hacer("estado") is in {"listo", "directo", "terminal"} then
				abrir()
				return
			end if
			delay 1
		end repeat
		display dialog "Está tardando más de lo normal. Espera un poco y vuelve a pulsar el icono." buttons {"Vale"} default button 1 with title "Traductor"
	else if ahora is "cargando" then
		display dialog "El traductor está arrancando. Prueba otra vez en un momento." buttons {"Apagar", "Vale"} default button "Vale" with title "Traductor"
		if button returned of result is "Apagar" then hacer("apagar")
	else if ahora is "terminal" then
		display dialog "El traductor está abierto en una ventana de Terminal. Para apagarlo, cierra esa ventana." buttons {"Vale", "Abrir la página"} default button "Abrir la página" with title "Traductor"
		if button returned of result is "Abrir la página" then abrir()
	else
		set aviso to "El traductor está encendido."
		if ahora is "directo" then set aviso to "El traductor está TRANSMITIENDO. Si lo apagas, se corta para todos."
		display dialog aviso buttons {"Cancelar", "Apagar", "Abrir la página"} default button "Abrir la página" cancel button "Cancelar" with title "Traductor"
		if button returned of result is "Apagar" then
			hacer("apagar")
		else
			abrir()
		end if
	end if
end run
