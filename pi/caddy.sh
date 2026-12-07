#!/bin/sh
# Zugriff von aussen ueber MyFRITZ-Namen: HTTPS + Passwort davor (Caddy)
# Aufruf auf dem Pi:  cd ~/wohnungstracker && sh pi/caddy.sh
set -e
printf "MyFRITZ-Adresse des Pi (z.B. pi04.abc123xyz.myfritz.net): "; read NAME
printf "Benutzername fuer die Anmeldung: "; read LOGIN
sudo apt install -y caddy
echo "Jetzt das Passwort fuer die Anmeldung festlegen (2x eingeben, wird nicht angezeigt):"
HASH="$(caddy hash-password)"
sudo tee /etc/caddy/Caddyfile >/dev/null <<CFG
$NAME {
	basicauth {
		$LOGIN $HASH
	}
	reverse_proxy localhost:8765
}
CFG
sudo systemctl restart caddy
sleep 5
echo
echo "Fertig. Von aussen: https://$NAME"
echo "Falls es nicht klappt:  sudo journalctl -u caddy -n 40"
