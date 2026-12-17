#!/usr/bin/env bash
# Push the app to the Pi over SSH (Linux, macOS, WSL, Git Bash).
#   ./deploy.sh            copy files + restart the service
#   ./deploy.sh --setup    first time: copy files + run setup_pi.sh on the Pi
# Override defaults with env vars:  PI_HOST=192.168.50.2 PI_USER=robin ./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"

PI_HOST="${PI_HOST:-raspberrypi.local}"
PI_USER="${PI_USER:-pi}"
APP_DIR="${APP_DIR:-impedance-gui}"          # relative to the Pi user's home
TARGET="$PI_USER@$PI_HOST"

echo "==> Uploading to $TARGET:~/$APP_DIR"
if command -v rsync >/dev/null; then
  rsync -az --delete \
    --exclude '.venv' --exclude '__pycache__' --exclude 'config.json' --exclude 'display.conf' --exclude '.git' \
    ./ "$TARGET:$APP_DIR/"
else
  ssh "$TARGET" "mkdir -p $APP_DIR"
  scp -r server.py requirements.txt kiosk.sh setup_pi.sh setup_wifi.sh static "$TARGET:$APP_DIR/"
fi

if [ "${1:-}" = "--setup" ]; then
  ssh -t "$TARGET" "bash ~/$APP_DIR/setup_pi.sh"
elif [ "${1:-}" = "--wifi" ]; then
  # AP_SSID="MyDevice" AP_PASS="at-least-8-chars" ./deploy.sh --wifi   (optional: AP_COUNTRY=DE)
  : "${AP_SSID:?set AP_SSID}"; : "${AP_PASS:?set AP_PASS (8-63 characters)}"
  ssh -t "$TARGET" "sed -i 's/\r$//' ~/$APP_DIR/setup_wifi.sh; bash ~/$APP_DIR/setup_wifi.sh $(printf %q "$AP_SSID") $(printf %q "$AP_PASS") ${AP_COUNTRY:-DE}"
else
  echo "==> Restarting service"
  ssh "$TARGET" "sudo systemctl restart impedance-gui.service && systemctl is-active impedance-gui.service"
  echo "==> Reloading kiosk browser"
  ssh "$TARGET" "pkill -f 'user-data-dir=.*impedance-kiosk' || true; (nohup ~/$APP_DIR/kiosk.sh >/dev/null 2>&1 &)" || true
fi
echo "==> Done"
