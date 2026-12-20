#!/bin/sh
# Meldet die IPv6-Adresse des Pi an ipv64.net (AAAA von wohnungstracker.ipv64.de).
# IPv4-Besucher kommen ueber CDN64 ("Nur IPv4 ueber CDN64"), IPv6-Besucher direkt auf den Pi.
# ~/.ipv64 enthaelt den Domain-Key (oder die komplette Update-URL von ipv64 - der Key wird herausgezogen).
# Free-Konto: max. 64 Updates/Tag -> nur melden, wenn sich die Adresse aendert (oder einmal am Tag).
DOMAIN=wohnungstracker.ipv64.de
LAST="$HOME/.ipv64.last"
RAW=$(tr -d '\r\n ' < "$HOME/.ipv64")
case "$RAW" in
  *key=*) KEY=$(printf %s "$RAW" | sed 's/.*key=//; s/&.*//') ;;
  *) KEY="$RAW" ;;
esac
[ -n "$KEY" ] || { echo "kein Key in ~/.ipv64"; exit 1; }
# WLAN bevorzugt (Portfreigabe in der FRITZ!Box zeigt auf die WLAN-Kennung), sonst Kabel
for IF in wlan0 eth0; do
  IP6=$(ip -6 -o addr show dev $IF scope global 2>/dev/null | grep -v temporary | grep -v deprecated | awk '{print $4}' | cut -d/ -f1 | grep -vi '^f[cd]' | head -n1)
  [ -n "$IP6" ] && break
done
[ -n "$IP6" ] || { echo "keine IPv6-Adresse gefunden"; exit 1; }
if [ "$(cat "$LAST" 2>/dev/null)" = "$IP6" ] && [ -n "$(find "$LAST" -mmin -1440 2>/dev/null)" ]; then
  exit 0   # unveraendert und heute schon gemeldet
fi
RES=$(curl -fsS --max-time 20 "https://ipv64.net/nic/update?key=$KEY&domain=$DOMAIN&ip6=$IP6") || { echo "$(date '+%F %T') Fehler beim Update"; exit 1; }
echo "$(date '+%F %T') $IP6 -> $RES"
case "$RES" in *good*|*nochg*|*success*) echo "$IP6" > "$LAST" ;; esac
