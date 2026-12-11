# 🏠 Wohnungstracker Düsseldorf

Behält den **kompletten Mietwohnungsmarkt in Düsseldorf** im Blick: Ein Raspberry Pi scannt mehrmals
täglich alle Mietwohnungs-Inserate bei ImmoScout24, speichert jede Wohnung mit ihrem Verlauf in einer
SQLite-Datenbank und zeigt alles in einer eigenen Web-Oberfläche – von unterwegs per Handy erreichbar.

Statt nur „was ist gerade online“ beantwortet der Tracker auch:
*Wie schnell sind Wohnungen in meinem Viertel weg? Was ist ein fairer Preis pro m²? Welche Wohnung ist neu, welche wurde günstiger?*

> Privates Projekt für die eigene Wohnungssuche – nicht für den öffentlichen Betrieb gedacht.

---

## ✨ Funktionen

**Übersicht**
- Kennzahlen: aktive Inserate, neu in den letzten 7 Tagen, Median Kalt-/Warmmiete, wie viele Tage Wohnungen im Schnitt online sind, Anteil privater Anbieter, Anteil „zuerst nur für Plus-Mitglieder“
- Diagramme: aktive Inserate pro Tag, neue Inserate pro Woche, €/m²-Entwicklung, „Wie schnell sind Wohnungen weg?“, Zimmerzahl, Stadtteile im Vergleich, privat vs. Makler, aktivste Anbieter

**Inserate-Liste**
- **NEU-Markierung** für Wohnungen, deren Details noch nicht geöffnet wurden – geräteübergreifend gespeichert
- Sortierbar nach Erscheinungsdatum, Miete, €/m², Fläche, Einzugsdatum, Online-Dauer …
- Hinweise direkt in der Zeile: **↓ Preis** (Mietsenkung), **gefragt**, **privat**, **weg seit …**
- Einzugsdatum farbig markiert, Ausstattung als kurze Tags (Balkon, EBK, Aufzug …)
- Rotes **Miete**-Tag, wenn die Beschreibung eine Mindestmietdauer bzw. einen Kündigungsverzicht/-ausschluss nennt (Texterkennung in `tracker.py`, `has_min_rent`)
- Wohnungen mit eigenem Status (angefragt, abgesagt …) verschwinden aus der Liste und stehen nur noch in der Merkliste

**Chat (Tobias ↔ Tessa)**
- Wohnungen aus der Detailansicht mit „📨 An … schicken“ verschicken – erscheinen als Karte mit Foto, Klick öffnet das Exposé
- Freitext-Nachrichten; eingefügte ImmoScout-Links werden automatisch zur Wohnungskarte
- Zähler für ungelesene Nachrichten am Reiter und im Browser-Tab, „gelesen“-Anzeige; aktualisiert sich alle 10 Sekunden
- Wer schreibt, wird geraten (Zugriff aus Brasilien = Tessa) und lässt sich oben im Chat umstellen – wird pro Gerät gemerkt
- Nachrichten liegen in der Datenbank (Tabellen `chat`, `chat_read`) und sind damit Teil der Sicherung

**Karte**
- Alle Inserate mit Koordinaten, eingefärbt nach Kaltmiete pro m²
- Eigene Suchgebiete als Polygon (z. B. „Unser Radius“) – konfigurierbar in `config.json`

**Merkliste & eigene Notizen**
- ★ Merken, eigener Status (*interessant → angefragt → Besichtigung → beworben → zugesagt/abgesagt*) und Freitext-Notizen pro Wohnung
- Gemerkte Wohnungen bleiben sichtbar, auch nachdem sie vom Markt verschwunden sind

**Filter & Suchprofile**
- Filter nach Stadtteil/Bezirk (alle 50 Düsseldorfer Stadtteile), Gebiet, Kalt-/Warmmiete, Zimmer, Fläche,
  Einzugstermin, Ausstattung, privat/Makler, Zeitraum und Freitext (auch in eigenen Notizen)
- Filterkombinationen als **Suchprofile** speichern und mit einem Klick wieder aufrufen

**Sonstiges**
- Detailansicht mit allen Eckdaten, Preisverlauf und Mini-Karte
- Scan per Knopfdruck aus der Oberfläche starten
- Hell-/Dunkelmodus, eigene Ansicht fürs Handy
- Keine externen Python-Pakete nötig – nur die Standardbibliothek

---

## 🧭 Aufbau

```
                 ┌──────────────── Raspberry Pi 4 (PI04) ────────────────┐
 Handy / PC      │                                                       │
 ──HTTPS──────▶  │  Caddy (:443, Let's Encrypt, Passwortschutz)          │
 wohnungstracker │        │                                              │
 .dynv6.net      │        ▼                                              │
                 │  server.py (:8765)  ◀──▶  wohnungen.db (SQLite)  ◀──┐  │
                 │   Oberfläche + API                                   │  │
                 │                                       tracker.py daily  │
                 │                                       (Cron 6/8/10/14/18 Uhr)
                 └───────────────────────────────────────────────────────┘
```

---

## 📁 Projektstruktur

| Datei / Ordner | Inhalt |
|---|---|
| `tracker.py` | Scanner, Datenbank und Kommandozeile |
| `server.py` | Web-Server und API für die Oberfläche |
| `ui/index.html` | Komplette Oberfläche (eine Datei, Leaflet für Karten) |
| `config.json` | Scan-Einstellungen und Suchgebiete (Polygone) |
| `suchprofile.json` | In der Oberfläche gespeicherte Suchprofile |
| `pi/setup.sh` | Richtet Dienst, Scan-Zeitplan, Zeitzone, Neustart-Regeln und WLAN ein |
| `pi/caddy.sh` | HTTPS + Passwortschutz mit Caddy |
| `pi/dyndns.sh` | Eigener Name über dynv6 + IPv6-Update alle 5 Minuten |
| `pi/git-sichern.sh` | Nächtliche Sicherung des Codes nach GitHub |
| `pi/db-export.sh` | Erzeugt eine konsistente Kopie der Datenbank für das Backup |

**Nicht im Repo** (siehe `.gitignore`): die Datenbank `wohnungen.db`, Logs und Berichte.
**Geheimnisse** liegen nur auf dem Pi: dynv6-Token in `~/.dynv6`, Login-Hash in `/etc/caddy/Caddyfile`.

---

## ⌨️ Befehle

```sh
python3 tracker.py scan      # kompletter Scan, Datenbank aktualisieren
python3 tracker.py report    # HTML-Bericht erzeugen (report.html)
python3 tracker.py daily     # scan + report (läuft per Cron)
python3 tracker.py serve     # Oberfläche auf http://localhost:8765
python3 tracker.py probe     # Testabruf einer Seite, Rohdaten nach debug/
python3 tracker.py reparse   # gespeicherte Rohdaten neu auswerten
```

`serve` versteht zusätzlich `--host 0.0.0.0` (im Heimnetz erreichbar), `--port`, `--no-browser` und `--demo`.

---

## ⏱️ Zeitplan auf dem Pi

| Wann | Was |
|---|---|
| 6, 8, 10, 14, 18 Uhr | Scan (`tracker.py daily`) |
| alle 5 Minuten | IPv6-Adresse an dynv6 melden |
| 3:30 Uhr | Code-Änderungen nach GitHub sichern |
| bei Anmeldung am PC | Datenbank auf den Windows-PC sichern |

Oberfläche (`wohnungstracker.service`) und Caddy starten nach Absturz oder Neustart automatisch.

---

## 🌐 Zugriff von außen

Die Oberfläche ist unter **https://wohnungstracker.dynv6.net** erreichbar (mit Login).

⚠️ Der Anschluss (NetCologne) läuft über **DS-Lite** – es gibt keine eigene öffentliche IPv4-Adresse.
Der Tracker ist daher **nur per IPv6** erreichbar. In Netzen ohne IPv6 (manche Mobilfunk-, Firmen- oder
Hotel-WLANs) klappt der Zugriff nicht. Abhilfe: bei NetCologne Dual-Stack mit öffentlicher IPv4 beantragen
oder einen Cloudflare Tunnel einrichten.

FRITZ!Box-Einstellungen:
- Portfreigaben 80 + 443 (IPv4 + IPv6) auf den Pi (`192.168.178.10`)
- DNS-Rebind-Schutz: Ausnahme für `wohnungstracker.dynv6.net`
- Keine DynDNS in der FRITZ!Box – das übernimmt der Pi selbst

---

## 🔧 Neu aufsetzen (z. B. neue SD-Karte)

```sh
git clone git@github.com:tobeiies/Wohnungstracker.git ~/wohnungstracker
cd ~/wohnungstracker
sh pi/setup.sh      # Dienst, Scan-Zeitplan, Zeitzone, Neustart-Regeln, WLAN-Energiesparen aus
sh pi/caddy.sh      # HTTPS + Passwort (Caddy)
sh pi/dyndns.sh     # dynv6-Name + IPv6-Update alle 5 Minuten
```

Danach die letzte Datenbank-Sicherung zurückspielen (siehe unten) und die nächtliche GitHub-Sicherung
wieder einrichten:

```sh
( crontab -l; echo "30 3 * * * $HOME/wohnungstracker/pi/git-sichern.sh >> $HOME/git-sichern.log 2>&1" ) | crontab -
```

Dafür braucht der Pi einen Deploy-Key mit Schreibrecht (GitHub → Settings → Deploy keys).

---

## 💾 Sicherung

| Was | Wo | Wann | Aufbewahrung |
|---|---|---|---|
| Code, Oberfläche, Config, Suchprofile | GitHub (privat) | nachts 3:30 Uhr, nur bei Änderungen | komplette Git-Historie |
| Datenbank (Scans, Notizen, Sterne, NEU-Status) | Windows-PC: `C:\Users\tobia\Wohnungstracker-Backup\` | täglich bei Anmeldung, stündlicher Nachholversuch | erste Sicherung jeder Woche dauerhaft, alle anderen 14 Tage |

Die Datenbank-Sicherung läuft über die Windows-Aufgabe **„Wohnungstracker DB-Sicherung“**:
`pi/db-export.sh` erstellt auf dem Pi eine konsistente, gepackte Kopie (auch während eines Scans sicher),
der PC holt sie per `scp` ab. Protokoll: `backup.log` im Sicherungsordner.

**Datenbank wiederherstellen:**
1. Gewünschte `wohnungen_JJJJ-MM-TT.db.gz` entpacken (z. B. mit 7-Zip)
2. Als `wohnungen.db` nach `~/wohnungstracker/` auf den Pi kopieren
3. `sudo systemctl restart wohnungstracker`

---

## 🩺 Wenn etwas nicht geht

| Problem | Nachsehen |
|---|---|
| Seite nicht erreichbar | `systemctl status wohnungstracker caddy` · `sudo journalctl -u caddy -n 40` |
| Domain zeigt auf falsche Adresse | `cat ~/dynv6.log` |
| Keine neuen Inserate | `cat ~/wohnungstracker/letzter_lauf.txt` · `tail ~/wohnungstracker/tracker.log` |
| GitHub-Sicherung | `cat ~/git-sichern.log` |
| Datenbank-Sicherung | `backup.log` im Sicherungsordner auf dem PC |
| Pi hat Probleme mit Strom/Hitze | `vcgencmd get_throttled` (sollte `0x0` sein) · `vcgencmd measure_temp` |
