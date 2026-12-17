#!/usr/bin/env bash
# One-time setup, run ON the Pi (deploy.sh --setup does this for you).
# Installs the Python venv, a systemd service for the server and the Chromium
# kiosk autostart (Raspberry Pi OS with labwc, the default on Pi 5).
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_NAME="$(id -un)"
PERSIST_UART2_OVERLAY="${PERSIST_UART2_OVERLAY:-0}"

echo "==> Python venv + dependencies"
sudo apt-get install -y python3-venv python3-pip udisks2 curl >/dev/null
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --quiet --upgrade pip
"$APP_DIR/.venv/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"

echo "==> Serial permissions (group dialout)"
sudo usermod -aG dialout "$USER_NAME"

echo "==> GPIO UART2 (pins 7/29 = GPIO4 TXD / GPIO5 RXD -> /dev/ttyAMA2)"
sudo raspi-config nonint do_serial_cons 1 || true      # no login shell on the serial port
if grep -q 'Raspberry Pi 5' /proc/cpuinfo; then
  if [ "$PERSIST_UART2_OVERLAY" = "1" ]; then
    CFG=/boot/firmware/config.txt
    [ -f "$CFG" ] || CFG=/boot/config.txt
    grep -q '^dtoverlay=uart2-pi5' "$CFG" || echo 'dtoverlay=uart2-pi5' | sudo tee -a "$CFG" >/dev/null
  else
    echo "UART2 overlay is not being written to boot config. Load it after setup with: sudo dtoverlay uart2-pi5"
  fi
else
  echo "UART2 GPIO overlay requires Raspberry Pi 5" >&2
  exit 1
fi

echo "==> systemd service"
sudo tee /etc/systemd/system/impedance-gui.service >/dev/null <<EOF
[Unit]
Description=Impedance spectroscopy GUI server
After=network.target

[Service]
User=$USER_NAME
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/uvicorn server:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable impedance-gui.service
sudo systemctl restart impedance-gui.service

echo "==> Kiosk autostart (labwc)"
chmod +x "$APP_DIR/kiosk.sh"
AUTOSTART="$HOME/.config/labwc/autostart"
mkdir -p "$(dirname "$AUTOSTART")"
touch "$AUTOSTART"
sed -i '/# BEGIN impedance-gui/,/# END impedance-gui/d' "$AUTOSTART"
cat >>"$AUTOSTART" <<EOF
# BEGIN impedance-gui
$APP_DIR/kiosk.sh &
# END impedance-gui
EOF

echo "==> Disable screen blanking"
sudo raspi-config nonint do_blanking 1 || true

if [ -f "$HOME/.config/wayfire.ini" ] && ! pgrep -x labwc >/dev/null && pgrep -x wayfire >/dev/null; then
  echo "WARNING: this Pi runs Wayfire, not labwc. Switch to labwc with 'sudo raspi-config'"
  echo "         (Advanced Options > Wayland) or add $APP_DIR/kiosk.sh to the [autostart] of wayfire.ini."
fi

echo
echo "Done. Reboot to test the full autostart:  sudo reboot"
echo "(A new login is needed for the dialout group to apply to your own shell; the service already has it.)"
