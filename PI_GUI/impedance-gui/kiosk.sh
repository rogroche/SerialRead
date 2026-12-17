#!/usr/bin/env bash
# Starts Chromium in kiosk mode once the GUI server answers.
URL="http://127.0.0.1:8000/?kiosk=1"
BROWSER="$(command -v chromium-browser || command -v chromium)"
[ -z "$BROWSER" ] && { echo "Chromium not found" >&2; exit 1; }

until curl -sf -o /dev/null "http://127.0.0.1:8000/"; do sleep 0.5; done

# Make the script work when started over SSH (deploy.sh) as well as from labwc autostart
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
if [ -z "${WAYLAND_DISPLAY:-}" ]; then
  WAYLAND_DISPLAY="$(ls "$XDG_RUNTIME_DIR" 2>/dev/null | grep -m1 '^wayland-[0-9]*$' || true)"
  export WAYLAND_DISPLAY
fi

# Screen rotation. Optional override file (kept on the Pi, never overwritten by deploy):
#   echo "TRANSFORM=270" > ~/impedance-gui/display.conf     # 90, 270, 180 or normal
#   echo "OUTPUT=DSI-2"  >> ~/impedance-gui/display.conf     # only if the wrong screen is rotated
TRANSFORM=90
OUTPUT=""
CONF="$(dirname "$(readlink -f "$0")")/display.conf"
[ -f "$CONF" ] && . "$CONF"
if command -v wlr-randr >/dev/null; then
  [ -z "$OUTPUT" ] && OUTPUT="$(wlr-randr 2>/dev/null | awk '/^[^ ]/{print $1; exit}')"
  [ -n "$OUTPUT" ] && wlr-randr --output "$OUTPUT" --transform "$TRANSFORM" || true
fi

# avoid the "Chromium didn't shut down correctly" bubble after power loss
PROFILE="$HOME/.config/impedance-kiosk"
mkdir -p "$PROFILE/Default"
sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"Crashed"/"exit_type":"Normal"/' \
  "$PROFILE/Default/Preferences" 2>/dev/null || true

exec "$BROWSER" \
  --kiosk --user-data-dir="$PROFILE" \
  --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
  --no-first-run --disable-translate --password-store=basic \
  --overscroll-history-navigation=0 --disable-pinch \
  --ozone-platform=wayland --enable-wayland-ime \
  "$URL"
