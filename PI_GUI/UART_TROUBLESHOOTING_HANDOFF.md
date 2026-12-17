# Raspberry Pi UART Troubleshooting Handoff

## Goal

Restore reliable UART communication between the Raspberry Pi 5 GUI and the impedance-measurement PCB. The GUI’s Connect action sends `MODE,GET\r\n` at 115200 baud and considers the PCB verified when it receives a line containing `Current mode:`.

The separate STM32 PCB project is **read-only** unless the user explicitly authorizes changes. No PCB firmware changes were made during this troubleshooting.

## Current setup

- Pi: Raspberry Pi 5 Model B Rev 1.1, hostname `ImpedanceSpectroscopie`, reachable over Ethernet at `192.168.50.2`.
- GUI project: `C:\Users\WHB Robin\Documents\python\PI_GUI\impedance-gui`.
- GUI runs as `impedance-gui.service` and is reachable over the Pi-hosted Wi-Fi hotspot at `http://10.42.0.1:8000`.
- Hotspot SSID is `Impedance`. Do not put its password in this handoff; ask the user if needed.
- The Pi’s `wlan0` had address `10.42.0.1`; Ethernet remains available for SSH/deployment. The hotspot is working. Phone Firefox initially tried HTTPS; use explicit `http://`.
- GUI is being switched to `/dev/ttyAMA2`, 115200 baud, 8N1, for UART2 on GPIO4/5.
- Pi RX listener script: `C:\Users\WHB Robin\Documents\python\PI_GUI\impedance-gui\uart_listen.py`. It listens only on `/dev/ttyAMA2`; it asks the GUI to release the port and requests reconnection when stopped with Ctrl+C.
- ST-Link programmer: MB1440C connected to the PCB through STDC14. FT232 previously powered the PCB at 3.3 V, but the PCB requires 5 V input before its onboard 5 V / 3.3 V rails. With correct 5 V board power, the PCB responds to the FT232 UART. This was an undervoltage issue, not evidence that the programmer enables UART.

## Verified Pi UART mapping

The Pi’s current device names are unusual, so do not assume `/dev/serial0` is the GPIO header UART:

- `/dev/serial0` resolves to `/dev/ttyAMA10`.
- The live device-tree `uart0` alias points to RP1 `serial@30000`, which sysfs maps to `/dev/ttyAMA0`.
- `pinctrl get 14-15` reports GPIO14 as `TXD0` and GPIO15 as `RXD0`.
- Therefore, on this Pi, physical pin 8 TX / pin 10 RX use **`/dev/ttyAMA0`**. `/dev/ttyAMA10` is a different UART.
- The GUI default and saved Pi configuration were changed to `/dev/ttyAMA0`; GUI process fd checks confirmed it opens `/dev/ttyAMA0`.
- Both `serial-getty@ttyAMA0` and `serial-getty@ttyAMA10` were inactive.
- `dtoverlay=uart0-pi5` and `dtparam=uart0=on` are present in `/boot/firmware/config.txt`.

### UART2 alternate-pin test (Dec 10, 2026)

- Pi 5's installed overlay documentation confirms `uart2-pi5` maps UART2 to GPIO4/5 (physical
  pins 7 TX and 29 RX). GPIO4/5 were unassigned before loading the overlay.
- Loaded `uart2-pi5` dynamically. `pinctrl` then reported GPIO4 as TXD2 and GPIO5 as RXD2;
  `/dev/ttyAMA2` appeared.
- With the isolated jumper between physical pins 7 and 29, `/dev/ttyAMA2` looped back exact
  byte sequences at both 115200 and 50 baud.
- This confirms UART2 and its GPIO4/5 loopback work. It does not by itself prove UART0's pins are
  defective or verify the PCB handshake on UART2.
- The GUI is being changed to use `/dev/ttyAMA2`, and `setup_pi.sh` now adds the persistent
  `dtoverlay=uart2-pi5` setting. The overlay needs a reboot to be enabled automatically after
  future restarts. The PCB's UART wires still need to be moved from pins 8/10 to pins 7/29.

## Findings so far

### Device and Pi RX

- The PCB boots (user observes its firmware-controlled LED), but without adequate 5 V board input it did not provide UART output. With adequate power, the FT232 UART works with the PCB.
- A standalone listener on the Pi received text sent from the PC through the FT232 TX into Pi physical pin 10. This confirms Pi RX on `/dev/ttyAMA0` can receive data.
- The FT232 was verified independently: its TXD-to-RXD self-loopback on COM6 echoed `FT232_LOOPBACK`.
- FT232 ground and Pi ground continuity was checked; continuity was also confirmed from Pi pin 8 to FT232 RXD.

### TX tests

- GUI and standalone direct writes to `/dev/ttyAMA0` are logged / accepted by pySerial, but no bytes appeared in the FT232 raw COM6 receiver at 115200, 9600, or 300 baud. Matched-rate raw captures reported zero received bytes.
- Direct writes through `/dev/ttyAMA10` also did not appear at the FT232.
- Pin 8-to-pin 10 jumper continuity was measured with power off and read near 0 ohms.
- With the jumper installed, Pi local UART loopback reads returned no echo at 115200 and at 50 baud.
- With GPIO15 (pin 10 RX) temporarily changed from pull-up to no-pull using `pinctrl set 15 pn`, the 50-baud local loopback succeeded; the 115200 loopback still did not. The original pull-up was restored with `pinctrl set 15 pu`, and GPIO15 remained ALT4/RXD0.
- A jumper-in scope observation reported pin 8 staying near 3.3 V with only about 0.1 V change, despite the no-jumper slow test having full swing. At that time the PCB, FT232, and second scope probe were disconnected. The unexpectedly large loading effect is not explained yet.
- With the jumper removed and scope CH1 on pin 8, a 50-baud `0x00` pattern showed a clear transition from 3.3 V to 0 V for about 180 ms followed by about 20 ms high. This is consistent with a 10-bit UART frame at 50 baud and confirms pin 8 can be driven low.
- At 50 baud, the `0xFF` phase was described as a square signal with roughly 90% low / 10% high, inconsistent with the expected inverse pattern; scope trigger/history may have obscured the observation.
- A later 115200-baud `0x00` scope capture on pin 8 (jumper removed, GUI disconnected) showed max 3.3 V, min about 1 V, a sloped/discharging-capacitor-like falling edge, sharp rising edge, and about 80 µs period. This is not a clean 0–3.3 V UART low. It may reflect measurement/probe/setup or an electrical issue; it is not yet resolved.
- Repeating the 115200 capture with a 10× probe and matching scope channel setting was proposed but **not completed**.
- A repeated two-channel scope test (CH1 pin 8, CH2 pin 10, jumper fitted) did not trigger on either channel at 1.5 V. It yielded no usable comparison.

### GUI / deployment

- GUI default serial port and saved Pi `config.json` currently use `/dev/ttyAMA0`.
- Existing serial-link unit test passed after the UART port correction.
- `server.py` compiled successfully; `setup_pi.sh` passed `bash -n`.
- A standalone listener was deployed to the Pi. Direct one-off tests disconnected the GUI first; most tests requested GUI reconnection afterward.
- The latest scope test ended with the GUI connection requested. Verify it currently owns `/dev/ttyAMA0` before any direct UART test.
- Do not run two serial readers or writers against the same UART at once. Check `/proc/<service-pid>/fd` or use the API to disconnect before tests.

## PCB firmware evidence (read-only inspection)

- PCB UART is STM32 USART2 at 115200, 8N1, no flow control.
- USART2 TX/RX map to PA2/PA3; user wiring previously identified Pi pin 8 TX → PCB PA3 RX and Pi pin 10 RX ← PCB PA2 TX, with common ground.
- `App_Run()` blocks waiting for UART input. The LED toggles before `App_Run()`, so the LED indicates execution reached the loop but does not prove UART TX works.
- `MODE,GET` should produce a `Current mode: ...` logger response.

## Best next steps

1. Move PCB TX/RX wires to Pi pin 7 (GPIO4 TX) and pin 29 (GPIO5 RX), with common ground. Verify the PCB handshake through `/dev/ttyAMA2`.
2. Ensure `dtoverlay=uart2-pi5` is present in `/boot/firmware/config.txt`; reboot once to verify persistence.
3. If continuing UART0 diagnosis, isolate pin 8 and use slow 50-baud `0x00`/`0xFF` patterns to confirm expected opposite waveforms.
4. Verify the Rigol DS1104 probe factor against the physical probe switch. The last confirmed configuration was 1× probe and 1× channel setting, DC coupling, 1 MΩ input. A 10× repeat remains pending.
5. Do not connect the Pi TX pin to another transmitter. Disconnect PCB UART wires and FT232 TX during loopback tests.
6. Keep FT232 VCC disconnected when the PCB is powered from its required 5 V source.

## Safety and scope

- Do not modify the STM32 PCB repository or firmware without explicit permission.
- Do not connect 5 V to Pi GPIO or UART signal pins. UART logic at the Pi header is 3.3 V.
- For scope measurements, connect the scope ground clip to Pi GND (physical pin 6), never to a signal or supply pin.
- Restore the GUI serial connection after direct tests and confirm `/dev/ttyAMA2` is open.
