#!/bin/sh
# Naechtliche Sicherung nach GitHub: committet Aenderungen (Code, Suchprofile, Config) und pusht.
# Wird per Cron aufgerufen (siehe README). Die Datenbank ist per .gitignore ausgenommen.
cd "$(dirname "$0")/.." || exit 1
git add -A
if ! git diff --cached --quiet; then
  git commit -q -m "Automatische Sicherung $(date '+%Y-%m-%d %H:%M')"
fi
git push -q origin main 2>&1 && echo "$(date '+%F %T') ok ($(git log -1 --format=%h))"
