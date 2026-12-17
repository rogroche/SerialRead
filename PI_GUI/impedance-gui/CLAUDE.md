# Project handoff: Impedance spectroscopy GUI on Raspberry Pi 5

Read this first. It summarizes a long earlier chat so work can continue in a new session.

## Goal
Touch GUI on a Raspberry Pi 5 (touch display, Chromium kiosk, autostart) for an impedance
spectroscopy device. The device sends data to the Pi via UART on the GPIO pins (not USB).

## Architecture (all files in this folder)
- `server.py`: FastAPI backend. Reads UART (pyserial), pushes rows to the browser over `/ws`,
  sweep control (`POST /api/sweep`, `/api/stop`, `/api/send`), CSV export to USB (`/api/usb`,
  `/api/export`, `/api/eject`), CSV download for remote devices (`/api/export.csv`), settings
  (`/api/config`, stored in `config.json` on the Pi). `IMPEDANCE_SIM=1` runs a built-in simulator.
- `static/` (`index.html`, `app.js`, `app.css`): touch UI, plain JS and canvas plots.
  Bode (magnitude and phase), Nyquist, console tab, sweep form with on-screen numpad.
- `kiosk.sh`: rotates the screen (`wlr-randr`, default 90 degrees, override with `display.conf`
  on the Pi) and starts Chromium in kiosk mode.
- `setup_pi.sh`: first-time setup run ON the Pi: venv, systemd service `impedance-gui`,
  GPIO UART enable, labwc autostart for `kiosk.sh`.
- `setup_wifi.sh`: turns the Pi's Wi-Fi into a hotspot (NetworkManager, `10.42.0.1`),
  starts on boot, makes the server listen on `0.0.0.0`.
- `deploy.sh` (Linux/macOS/WSL) and `deploy.ps1` (Windows PowerShell): run on the PC, push the
  files over SSH. Options: `--setup` / `-Setup`, `--wifi` / `-Wifi -ApSsid -ApPass`.

## Device protocol
- Pi to device: `S,<start_hz>,<end_hz>,<step_hz>` (example `S,10000,50000,1000`). Stop command
  defaults to `X` (unverified, configurable in Settings).
- Device to Pi, one CSV line per point, 115200 baud:
  `frequency_hz,magnitude,phase,temperature_c_x100,humidity_rh_x100,sht30_status,mcp3422_status`
  Example: `18000,28,-8,2165,3605,0,0`. The format may change later: edit `columns` / `plot` /
  `display` in `config.json` or in the Settings dialog.
- `magnitude` is in dB relative to a reference signal; `phase` is in degrees. Nyquist and CSV
  `z_real` / `z_imag` use 10^(dB/20) (relative units, not ohms; a calibration would be needed
  for ohms). Config key `plot.mag_db`.
- UART on this Pi: `/dev/ttyAMA2` (GPIO4 TXD = physical pin 7, GPIO5 RXD = physical pin 29,
  GND = pin 6, 3.3 V). On Pi 5, enable it with `dtoverlay=uart2-pi5` in
  `/boot/firmware/config.txt` and reboot. This UART passed a local loopback at 115200 and 50 baud.
  `/dev/serial0` is a separate alias on this Pi and should not be used for this connection.

## Environment
- Dev PC: Windows 10/11, PowerShell, VS Code. Pi login with KiTTY. Pi user: `agmeier`.
- Direct Ethernet cable PC to Pi, fixed IPs: PC `192.168.50.1/24` (adapter "Ethernet 2"),
  Pi `192.168.50.2/24` (nmcli connection `direct`). The other adapter "Ethernet" is the university
  network, do not touch it. Windows may reset the fixed IP of "Ethernet 2" (APIPA 169.254.x.x),
  which makes SSH time out. Fixed on 2026-12-02: the PowerShell `New-NetIPAddress` commands did
  not take effect, setting the IPv4 address in the Windows dialog (`ncpa.cpl` -> Ethernet 2 ->
  Properties -> IPv4 -> `192.168.50.1` / `255.255.255.0`, no gateway, no DNS) worked, and
  `ping 192.168.50.2` now answers. The Pi side was correct all along (`eth0` = `192.168.50.2/24`).
  If SSH times out again, check `ipconfig` for "Ethernet 2" first.
- PowerShell needs `Set-ExecutionPolicy -Scope Process Bypass` once per window to run `deploy.ps1`.
  In PowerShell run `.\deploy.ps1`, never `./deploy.sh` (that opens VS Code).
- Wi-Fi hotspot password: the user chooses it (8-63 characters), not stored here.

## Status (as of 2026-12-02)
- Done and confirmed by the user: Pi boots and autostarts the GUI in the kiosk.
- Written but NOT confirmed on hardware: landscape rotation (touch mapping may be offset after
  rotating; if so, map the touch device to the output in `~/.config/labwc/rc.xml` using the name
  from `libinput list-devices`), Wi-Fi hotspot, CSV download button, dB magnitude handling,
  GPIO UART with the real device. The last deploy of this version to the Pi had not succeeded yet
  (SSH timed out because of the Ethernet IP problem above, now fixed: next step is
  `.\deploy.ps1 -PiHost 192.168.50.2 -PiUser agmeier`, then the `-Wifi` run).
- Nothing was run against a real server in the authoring sandbox (no PyPI access there), only
  syntax checks. Test with the simulator first:
  `python -m venv .venv; .venv/bin/pip install -r requirements.txt; IMPEDANCE_SIM=1 .venv/bin/uvicorn server:app --port 8000`

## Known weak spots / ideas
- `deploy.ps1` prints "Done" even when ssh/scp fail (native command errors do not stop it).
  Add `$LASTEXITCODE` checks.
- The server has no authentication; Wi-Fi password is the only protection.
- Nyquist is in relative units until a calibration against a known reference impedance exists.

## How the user wants to work
- Limited usage budget: work in small iterations, save files after each step, keep replies short.
- Reuse the existing files rather than rewriting them.
- Be honest about what is untested.
