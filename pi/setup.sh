#!/bin/sh
# Einrichtung auf dem Raspberry Pi:  cd ~/wohnungstracker && sh pi/setup.sh
set -e
DIR="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="$(id -un)"
PY="$(command -v python3)"
echo "Ordner: $DIR  Benutzer: $USER_NAME  Python: $($PY --version)"

# 1) Oberflaeche als Dienst (startet automatisch, auch nach Neustart)
sudo tee /etc/systemd/system/wohnungstracker.service >/dev/null <<UNIT
[Unit]
Description=Wohnungstracker Duesseldorf (Oberflaeche)
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$DIR
ExecStart=$PY tracker.py serve --no-browser --host 0.0.0.0 --port 8765
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
# Caddy (falls installiert) nach Abstuerzen ebenfalls automatisch neu starten
sudo mkdir -p /etc/systemd/system/caddy.service.d
printf '[Service]\nRestart=always\nRestartSec=5\n' | sudo tee /etc/systemd/system/caddy.service.d/restart.conf >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now wohnungstracker

# WLAN-Energiesparen aus (sonst ist der Pi zeitweise nicht erreichbar)
CONN="$(nmcli -t -f NAME,TYPE connection show --active 2>/dev/null | grep wireless | head -1 | cut -d: -f1)"
[ -n "$CONN" ] && sudo nmcli connection modify "$CONN" 802-11-wireless.powersave 2 || true

# 2) Scans um 6, 8, 10, 14 und 18 Uhr (bestehende Eintraege fuer den Tracker werden ersetzt)
LINE="0 6,8,10,14,18 * * * cd $DIR && $PY tracker.py daily > letzter_lauf.txt 2>&1"
( crontab -l 2>/dev/null | grep -v "tracker.py daily" ; echo "$LINE" ) | crontab -

# 3) Zeitzone fuer die Scan-Zeiten
sudo timedatectl set-timezone Europe/Berlin

IP="$(hostname -I | awk '{print $1}')"
echo
echo "Fertig. Oberflaeche im Heimnetz: http://$IP:8765  (oder http://$(hostname).local:8765)"
echo "Status pruefen:  systemctl status wohnungstracker"
echo "Scan-Zeitplan:   crontab -l"
