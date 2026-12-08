#!/bin/sh
# Laedt die kostenlose Laenderdatenbank von DB-IP (https://db-ip.com, CC BY 4.0) und behaelt nur
# die brasilianischen IP-Bereiche -> geo_br.csv (fuer das pinke Theme bei Zugriffen aus Brasilien).
# Laeuft monatlich per Cron; die Oberflaeche liest die Datei bei Aenderung automatisch neu ein.
set -e
cd "$(dirname "$0")/.."
TMP=/tmp/dbip-country.csv.gz
curl -fsS -o $TMP "https://download.db-ip.com/free/dbip-country-lite-$(date +%Y-%m).csv.gz" \
  || curl -fsS -o $TMP "https://download.db-ip.com/free/dbip-country-lite-$(date -d '-1 month' +%Y-%m).csv.gz"
zcat $TMP | grep ',BR' > geo_br.csv.new
[ "$(wc -l < geo_br.csv.new)" -gt 1000 ] && mv geo_br.csv.new geo_br.csv
rm -f $TMP geo_br.csv.new
echo "$(date '+%F %T') $(wc -l < geo_br.csv) Bereiche fuer BR"
