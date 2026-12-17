#!/usr/bin/env python3
"""Listen to the Pi GPIO UART while temporarily releasing it from the GUI."""

import json
import os
import pathlib
import subprocess
import time
import urllib.request
from datetime import datetime

import serial

PORT = "/dev/ttyAMA2"
BAUD = 115200
GUI_URL = "http://127.0.0.1:8000"


def set_gui_connection(action):
    request = urllib.request.Request(
        f"{GUI_URL}/api/{action}",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=3) as response:
        result = json.loads(response.read())
    if not result.get("ok"):
        raise RuntimeError(f"GUI {action} request failed: {result}")


def gui_has_uart_open():
    pid = subprocess.check_output(
        [
            "systemctl",
            "show",
            "-p",
            "MainPID",
            "--value",
            "impedance-gui.service",
        ],
        text=True,
    ).strip()
    if not pid or pid == "0":
        return False

    fd_dir = pathlib.Path("/proc") / pid / "fd"
    if not fd_dir.exists():
        return False
    for fd in fd_dir.iterdir():
        try:
            target = os.readlink(fd)
        except FileNotFoundError:
            continue
        if target == PORT:
            return True
    return False


def wait_for_gui_release(timeout=3):
    deadline = time.monotonic() + timeout
    while gui_has_uart_open():
        if time.monotonic() >= deadline:
            raise RuntimeError(f"GUI did not release {PORT}")
        time.sleep(0.05)


def main():
    print(f"Releasing {PORT} from the GUI...", flush=True)
    set_gui_connection("disconnect")
    try:
        wait_for_gui_release()
        with serial.Serial(
            port=PORT,
            baudrate=BAUD,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=1,
            xonxoff=False,
            rtscts=False,
            dsrdtr=False,
        ) as uart:
            print(
                f"Listening only on {PORT} at {BAUD} baud (8N1). "
                "Press Ctrl+C to stop.",
                flush=True,
            )
            while True:
                data = uart.read(256)
                if data:
                    timestamp = datetime.now().astimezone().isoformat(
                        timespec="milliseconds"
                    )
                    text = data.decode("utf-8", errors="backslashreplace")
                    print(
                        f"{timestamp} RX {len(data)} bytes | "
                        f"HEX {data.hex(' ')} | TEXT {text!r}",
                        flush=True,
                    )
    except KeyboardInterrupt:
        print("\nListener stopped.", flush=True)
    finally:
        print("Restoring the GUI UART connection...", flush=True)
        set_gui_connection("connect")
        print("GUI reconnect requested.", flush=True)


if __name__ == "__main__":
    main()
