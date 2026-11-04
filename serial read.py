import csv
from datetime import datetime
from pathlib import Path
import queue
import sys
import threading
import serial

#Der neue serial read! Jetzt auch für den Pi.

ser = None
csv_file = None
csv_header = [
    "frequency_hz",
    "vmag_mV",
    "vphs_mV",
    "temperature_c_x100",
    "humidity_rh_x100",
    "sht30_status",
    "mcp3422_status",
]
device_csv_header = ["command_number", *csv_header]


def write_uart(command: str) -> None:
    if ser is None or not ser.is_open:
        raise serial.SerialException("Serial port is not open")

    payload = (command + "\r\n").encode("ascii")
    ser.write(payload)
    ser.flush()
    print(f"Sent: {command}", flush=True)


def stop_sweep() -> None:
    if ser is None or not ser.is_open:
        raise serial.SerialException("Serial port is not open")

    ser.write(b"!")
    ser.flush()
    print("Sent: !", flush=True)


def get_userinput(commands: queue.Queue[str], shutdown: threading.Event) -> None:
    while not shutdown.is_set():
        try:
            command = input(
                "Waiting for command:"
            ).strip()
        except EOFError:
            print("\nInput terminated. Exiting.", flush=True)
            shutdown.set()
            return

        if command:
            commands.put(command)


def start_new_csv_file() -> None:
    global csv_file, csv_writer, csv_capture_started

    if csv_file is None:
        raise RuntimeError("CSV file is not open")

    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    csv_path = data_directory / f"DATA_{timestamp}.csv"
    new_csv_file = open(csv_path, "x", newline="", encoding="utf-8")
    new_csv_writer = csv.writer(new_csv_file)

    if csv_capture_started:
        new_csv_writer.writerow(csv_header)
        new_csv_file.flush()

    previous_csv_file = csv_file
    csv_file = new_csv_file
    csv_writer = new_csv_writer
    previous_csv_file.close()
    print(f"Switched data capture to {csv_path}", flush=True)


def send_user_command(command: str) -> None:
    if command.upper() == "NEW":
        start_new_csv_file()
        return

    if command == "!":
        stop_sweep()
        return

    write_uart(command)

try:
    ser = serial.Serial(
        port='COM6',
        baudrate=115200,
        bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE,
        stopbits=serial.STOPBITS_ONE,
        timeout=0.1,
        xonxoff=False,
        rtscts=False,
        dsrdtr=False,
    )
    print(f"Connected to {ser.port} at {ser.baudrate} baud", flush=True)
    print("Listening for UART data and writing each line to CSV...", flush=True)

    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    csv_filename = f"DATA_{timestamp}.csv"
    data_directory = Path(__file__).resolve().parent / "DATA"
    data_directory.mkdir(exist_ok=True)
    csv_path = data_directory / csv_filename
    csv_file = open(csv_path, "w", newline="", encoding="utf-8")
    print(f"Writing measurements to {csv_path}", flush=True)
    csv_writer = csv.writer(csv_file)
    csv_capture_started = False

    user_commands: queue.Queue[str] = queue.Queue()
    shutdown = threading.Event()
    input_thread = threading.Thread(
        target=get_userinput,
        args=(user_commands, shutdown),
        daemon=True,
    )
    input_thread.start()

    while not shutdown.is_set():
        while True:
            try:
                send_user_command(user_commands.get_nowait())
            except queue.Empty:
                break

        data = ser.readline()
        if not data:
            continue

        line = data.decode("utf-8", errors="replace").rstrip("\r\n")
        if not line:
            continue

        print(line, flush=True)

        if line in (",".join(csv_header), ",".join(device_csv_header)):
            if not csv_capture_started:
                csv_writer.writerow(csv_header)
                csv_file.flush()
                csv_capture_started = True
            continue

        if csv_capture_started:
            try:
                row = next(csv.reader([line]))
                if len(row) == len(device_csv_header):
                    row = row[1:]
                if len(row) == len(csv_header):
                    for value in row:
                        int(value)
                    csv_writer.writerow(row)
                    csv_file.flush()
            except (ValueError, csv.Error):
                continue

except KeyboardInterrupt:
    pass
except serial.SerialException as error:
    print(f"Serial connection error: {error}", file=sys.stderr)
finally:
    if csv_file is not None:
        csv_file.close()
    if ser is not None and ser.is_open:
        ser.close()
        print("\nSerial port closed")
