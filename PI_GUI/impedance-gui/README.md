# Impedance Analyzer GUI (Raspberry Pi 5, touch display)

Web UI in Chromium kiosk mode + small Python server (FastAPI) that talks to the
measurement device over UART.

## Features
- Sweep start / end / step with on-screen numpad → sends `S,<start>,<end>,<step>`
- Live Bode (|Z| and phase, log frequency) and Nyquist plot; tap a plot to read a point
- Console with timestamped RX / TX lines and a raw command line
- "Save to USB": CSV with all columns plus `z_real`, `z_imag`, with eject button
- Settings dialog: serial port, baud, line ending, stop command, column names, plot columns

## Direct Ethernet link PC <-> Pi (no router)
Easiest: fixed addresses.
- PC adapter: `192.168.50.1/24`, no gateway
- Pi (once, with keyboard/monitor or via the Imager's network settings):
  ```
  sudo nmcli con add type ethernet ifname eth0 con-name direct \
      ipv4.method manual ipv4.addresses 192.168.50.2/24
  ```
- Enable SSH (Raspberry Pi Imager → OS customisation) and copy your key:
  `ssh-copy-id <user>@192.168.50.2`

## Deploy
Linux / macOS / WSL / Git Bash:
```
PI_HOST=192.168.50.2 PI_USER=<user> ./deploy.sh --setup   # first time
PI_HOST=192.168.50.2 PI_USER=<user> ./deploy.sh           # every update
```
Windows PowerShell:
```
.\deploy.ps1 -PiHost 192.168.50.2 -PiUser <user> -Setup
.\deploy.ps1 -PiHost 192.168.50.2 -PiUser <user>
```
`--setup` needs internet on the Pi once (apt + pip). Share your PC's connection
with the Pi or plug the Pi into a router for that step.

## Device protocol (defaults, change in `config.json` on the Pi or in Settings)
- Pi → device: `S,10000,50000,1000` and a stop command (default `X`, adjust)
- Use **Connect** in the GUI to open and continuously listen on the UART. It sends
  `MODE,GET` with CR+LF until a `Current mode:` response verifies the PCB. If no
  response arrives, the UART stays open and keeps listening/retrying so startup
  output and a later PCB restart can still be observed. **Disconnect** closes it.
- Device → Pi, one CSV line per point:
  `frequency_hz,magnitude,phase,temperature_c_x100,humidity_rh_x100,sht30_status,mcp3422_status`
  e.g. `18000,28,-8,2165,3605,0,0`. Phase is assumed to be in degrees.
- If the format changes, edit `columns`, `plot` and `display` in `config.json`.
  `display` controls the "Latest reading" panel (`value = raw * scale`).
- On Raspberry Pi 5, this setup uses UART2 on GPIO4/5: physical pin 7 is TX and pin 29 is RX.
  Configure `dtoverlay=uart2-pi5` in `/boot/firmware/config.txt` and reboot after changing it.
  The GUI uses `/dev/ttyAMA2`; the overlay was verified with a successful local loopback at
  115200 and 50 baud. UART2 is not necessarily the device selected by `/dev/serial0`.

## Try it without hardware
```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
IMPEDANCE_SIM=1 .venv/bin/uvicorn server:app --port 8000   # open http://localhost:8000
```

## Landscape display
`kiosk.sh` rotates the screen with `wlr-randr` (default 90°). If it is upside down, or the wrong
screen is rotated, create `~/impedance-gui/display.conf` on the Pi (deploy never overwrites it):
```
TRANSFORM=270      # normal | 90 | 180 | 270
OUTPUT=DSI-2       # optional, find names with: wlr-randr
```
Then `./deploy.sh` (or `sudo reboot`). If touch is offset after rotating, the touch device must be mapped to the output in `~/.config/labwc/rc.xml`.

## Wi-Fi hotspot (remote access)
Run once, over the Ethernet link:
```
AP_SSID="Impedance" AP_PASS="choose-a-password" ./deploy.sh --wifi
.\deploy.ps1 -PiHost 192.168.50.2 -PiUser <user> -Wifi -ApSsid Impedance -ApPass choose-a-password
```
Join that Wi-Fi from a phone/laptop and open `http://10.42.0.1:8000`: same GUI, live plots, console,
sweep control and a "Download CSV" button. Everyone with the Wi-Fi password has full control.
