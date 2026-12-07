#!/bin/sh
# Konsistente, gepackte Kopie der Datenbank nach /tmp/wt-backup.db.gz (wird vom PC abgeholt).
set -e
python3 - <<'PY'
import sqlite3
s = sqlite3.connect("/home/tobias/wohnungstracker/wohnungen.db", timeout=60)
d = sqlite3.connect("/tmp/wt-backup.db")
s.backup(d); d.close(); s.close()
PY
gzip -f /tmp/wt-backup.db
echo OK
