# Wohnungstracker Düsseldorf

Scannt regelmäßig den Mietwohnungsmarkt in Düsseldorf, speichert alle Inserate in SQLite
und zeigt sie in einer Web-Oberfläche (Liste, Karte, Merkliste, Statistiken).

- `tracker.py` – Scanner + Kommandos (`daily`, `serve`, …)
- `server.py` – Web-Oberfläche/API (nur Python-Standardbibliothek)
- `ui/index.html` – Oberfläche
- `config.json` – Scan-Einstellungen und Gebiete, `suchprofile.json` – gespeicherte Suchprofile
- `pi/` – Einrichtungsskripte für den Raspberry Pi

Nicht im Repo (siehe `.gitignore`): die Datenbank `wohnungen.db`, Logs und Berichte.
Geheimnisse liegen nur auf dem Pi: dynv6-Token in `~/.dynv6`, Login-Hash in `/etc/caddy/Caddyfile`.

## Neu aufsetzen (z. B. neue SD-Karte)

```sh
git clone git@github.com:tobeiies/Wohnungstracker.git ~/wohnungstracker
cd ~/wohnungstracker
sh pi/setup.sh      # Dienst, Scan-Zeitplan, Zeitzone, Neustart-Regeln, WLAN-Energiesparen aus
sh pi/caddy.sh      # HTTPS + Passwort (Caddy)
sh pi/dyndns.sh     # dynv6-Name + IPv6-Update alle 5 Minuten
# Datenbank-Backup zurückspielen: wohnungen.db in den Ordner kopieren
```

In der FRITZ!Box: Portfreigaben 80/443 (IPv4 + IPv6) auf den Pi, DNS-Rebind-Ausnahme für den dynv6-Namen.

## Automatische Sicherung

Jede Nacht um 3:30 Uhr committet und pusht `pi/git-sichern.sh` alle Änderungen zu GitHub
(Cron-Eintrag des Users, Log in `~/git-sichern.log`). Einrichten auf einem neuen Pi:

```sh
( crontab -l; echo "30 3 * * * $HOME/wohnungstracker/pi/git-sichern.sh >> $HOME/git-sichern.log 2>&1" ) | crontab -
```
Dafür braucht der Pi einen Deploy-Key mit Schreibrecht (GitHub → Settings → Deploy keys).

## Datenbank-Sicherung

Die Datenbank ist nicht im Repo. Ein Windows-PC holt sie einmal täglich ab (Aufgabenplanung
„Wohnungstracker DB-Sicherung“, bei Anmeldung + stündlicher Nachholversuch): `pi/db-export.sh`
erzeugt auf dem Pi eine konsistente, gepackte Kopie, der PC lädt sie per scp und behält die erste Sicherung jeder Woche dauerhaft, alle anderen 14 Tage.
Wiederherstellen: `.db.gz` entpacken, als `wohnungen.db` in den Ordner legen, Dienst neu starten.
