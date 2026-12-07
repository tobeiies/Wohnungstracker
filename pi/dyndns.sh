#!/bin/sh
# Eigener Name fuer den Pi ueber dynv6.com (nur IPv6), alle 5 Minuten aktualisiert.
# Aufruf auf dem Pi:  cd ~/wohnungstracker && sh pi/dyndns.sh
set -e
printf "Hostname bei dynv6 (z.B. tobias-wohnung.dynv6.net): "; read HOST
printf "dynv6 HTTP-Token (wird nicht angezeigt): "; stty -echo; read TOKEN; stty echo; echo

# Token nur fuer dich lesbar ablegen
umask 077
cat > "$HOME/.dynv6" <<CONF
HOST=$HOST
TOKEN=$TOKEN
CONF

# Update-Skript: stabile IPv6-Adresse des Pi (keine temporaere) an dynv6 melden
cat > "$HOME/dynv6-update.sh" <<'UPD'
#!/bin/sh
. "$HOME/.dynv6"
IP6=$(ip -6 -o addr show scope global | grep -v temporary | grep -v deprecated | awk '{print $4}' | cut -d/ -f1 | grep -vi '^f[cd]' | head -n1)
[ -n "$IP6" ] || { echo "keine IPv6-Adresse gefunden"; exit 1; }
curl -fsS "https://dynv6.com/api/update?hostname=$HOST&token=$TOKEN&ipv6=$IP6"; echo " ($IP6)"
UPD
chmod 700 "$HOME/dynv6-update.sh"

# alle 5 Minuten ausfuehren
( crontab -l 2>/dev/null | grep -v dynv6-update.sh ; echo "*/5 * * * * $HOME/dynv6-update.sh > $HOME/dynv6.log 2>&1" ) | crontab -
"$HOME/dynv6-update.sh"

# Caddy auf den neuen Namen umstellen
sudo sed -i "1s/.*/$HOST {/" /etc/caddy/Caddyfile
sudo systemctl restart caddy
echo
echo "Fertig. In 1-2 Minuten erreichbar unter: https://$HOST"
echo "Pruefen: sudo journalctl -u caddy -n 15 --no-pager -o cat | grep -i -E 'error|certificate obtained'"
