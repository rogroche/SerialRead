#!/usr/bin/env bash
# Turn the Pi into a Wi-Fi hotspot that starts on every boot, run ON the Pi:
#   bash setup_wifi.sh "<ssid>" "<password, 8-63 characters>" [country, default DE]
# (deploy.sh --wifi does this for you.)
# Afterwards connect a phone/laptop to the network and open http://10.42.0.1:8000
# Note: the Pi's Wi-Fi is then an access point only, so it has no Wi-Fi internet any more.
# Stay connected over the Ethernet cable while running this script.
set -euo pipefail

SSID="${1:-}"; PASS="${2:-}"; COUNTRY="${3:-DE}"
if [ -z "$SSID" ] || [ "${#PASS}" -lt 8 ] || [ "${#PASS}" -gt 63 ]; then
  echo "usage: setup_wifi.sh \"<ssid>\" \"<password 8-63 chars>\" [country]" >&2
  exit 1
fi
CON="impedance-hotspot"

echo "==> Wi-Fi country ($COUNTRY) and radio"
sudo raspi-config nonint do_wifi_country "$COUNTRY" || true
sudo rfkill unblock wifi || true
sudo nmcli radio wifi on

IFACE="$(nmcli -t -f DEVICE,TYPE device | awk -F: '$2=="wifi"{print $1; exit}')"
[ -n "$IFACE" ] || { echo "No Wi-Fi interface found" >&2; exit 1; }

echo "==> dnsmasq (needed by NetworkManager to hand out addresses)"
dpkg -s dnsmasq-base >/dev/null 2>&1 || sudo apt-get install -y dnsmasq-base

echo "==> Hotspot '$SSID' on $IFACE (10.42.0.1)"
sudo nmcli con delete "$CON" >/dev/null 2>&1 || true
sudo nmcli con add type wifi ifname "$IFACE" con-name "$CON" autoconnect yes ssid "$SSID" \
  802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 6 \
  ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method disabled \
  wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$PASS" \
  connection.autoconnect-priority 100
sudo nmcli con up "$CON"

echo "==> Let the GUI server listen on the network (kiosk keeps using localhost)"
UNIT=/etc/systemd/system/impedance-gui.service
if grep -q -- '--host 127.0.0.1' "$UNIT"; then
  sudo sed -i 's/--host 127.0.0.1/--host 0.0.0.0/' "$UNIT"
  sudo systemctl daemon-reload
  sudo systemctl restart impedance-gui.service
fi

echo
echo "Done. Join Wi-Fi '$SSID' and open  http://10.42.0.1:8000"
