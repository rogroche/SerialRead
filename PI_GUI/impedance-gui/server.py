#!/usr/bin/env python3
"""Impedance spectroscopy GUI - backend.

Reads the UART of the measurement device, pushes data to the browser over a
websocket, sends sweep commands and exports CSV files to a USB stick.

Run:  uvicorn server:app --host 127.0.0.1 --port 8000
Test without hardware:  IMPEDANCE_SIM=1 uvicorn server:app
"""
import asyncio
import copy
import csv
import datetime as dt
import io
import json
import math
import os
import re
import subprocess
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

try:
    import serial
    import serial.tools.list_ports
except ImportError:  # allows running the simulator without pyserial
    serial = None

BASE = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("IMPEDANCE_CONFIG", BASE / "config.json"))
SIMULATE = os.environ.get("IMPEDANCE_SIM") == "1"
LINE_ENDINGS = {"lf": "\n", "crlf": "\r\n", "cr": "\r"}
MAX_POINTS = 50000

# ---------------------------------------------------------------------------
# Configuration (edit config.json or use the settings dialog in the GUI)
# ---------------------------------------------------------------------------
DEFAULT_CONFIG = {
    "serial": {"port": "/dev/ttyAMA2", "baud": 115200, "line_ending": "lf"},
    # Column names of one received CSV line, in order. Change here if the
    # device firmware changes.
    "columns": [
        "frequency_hz", "magnitude", "phase",
        "temperature_c_x100", "humidity_rh_x100",
        "sht30_status", "mcp3422_status",
    ],
    # Which columns feed the plots.
    "plot": {
        "freq": "frequency_hz", "mag": "magnitude", "phase": "phase",
        "phase_unit": "deg", "mag_unit": "dB", "mag_db": True,
    },
    # Side-panel readout. value = raw * scale
    "display": [
        {"col": "temperature_c_x100", "label": "Temp", "scale": 0.01, "unit": "°C", "digits": 2},
        {"col": "humidity_rh_x100", "label": "Humidity", "scale": 0.01, "unit": "%RH", "digits": 2},
        {"col": "sht30_status", "label": "SHT30", "scale": 1, "unit": "", "digits": 0},
        {"col": "mcp3422_status", "label": "MCP3422", "scale": 1, "unit": "", "digits": 0},
    ],
    # Commands sent to the device: "<sweep>,<start>,<end>,<step>"
    "commands": {"sweep": "S", "stop": "X"},
}


def load_config():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    try:
        user = json.loads(CONFIG_PATH.read_text())
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        print(f"config: ignoring {CONFIG_PATH}: {e}")
    return cfg


def save_config(cfg):
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
    tmp.replace(CONFIG_PATH)


# ---------------------------------------------------------------------------
# Hub: shared state + fan-out to websocket clients (thread safe)
# ---------------------------------------------------------------------------
class Hub:
    def __init__(self):
        self.cfg = load_config()
        self.rows = []                      # list of float lists, column order
        self.console = deque(maxlen=1000)
        self.clients = set()
        self.loop = None
        self.lock = threading.Lock()
        self.status = {
            "connected": False, "connecting": False, "listening": False,
            "port": "", "error": "",
        }
        self.sweep = None                   # dict or None
        self.link = None

    # -- broadcasting ------------------------------------------------------
    def emit(self, msg):
        if self.loop and self.clients:
            asyncio.run_coroutine_threadsafe(self._broadcast(json.dumps(msg)), self.loop)

    async def _broadcast(self, data):
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception:
                self.clients.discard(ws)

    # -- console -----------------------------------------------------------
    def log(self, kind, text):
        entry = {"t": dt.datetime.now().strftime("%H:%M:%S.%f")[:-3], "d": kind, "s": text}
        self.console.append(entry)
        self.emit({"type": "log", "e": entry})

    # -- status ------------------------------------------------------------
    def set_status(self, connected, port="", error="", connecting=False, listening=False):
        new = {
            "connected": connected, "connecting": connecting,
            "listening": listening, "port": port, "error": error,
        }
        if new != self.status:
            self.status = new
            self.emit({"type": "status", "status": new})

    # -- data --------------------------------------------------------------
    def on_line(self, line):
        """Called for every line received from the device."""
        row = self.parse(line)
        if row is None:
            self.log("rx", line)
            return
        self.log("rx", line)
        with self.lock:
            self.rows.append(row)
        self.emit({"type": "row", "row": row})
        self._check_sweep_done(row)

    def parse(self, line):
        cols = self.cfg["columns"]
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != len(cols):
            return None
        try:
            return [float(p) for p in parts]
        except ValueError:
            return None

    def _check_sweep_done(self, row):
        sw = self.sweep
        if not sw or not sw["running"]:
            return
        try:
            f = row[self.cfg["columns"].index(self.cfg["plot"]["freq"])]
        except ValueError:
            return
        if f >= sw["end"]:
            sw["running"] = False
            self.emit({"type": "sweep", "sweep": sw})

    def clear_rows(self):
        with self.lock:
            self.rows = []
        self.emit({"type": "clear"})

    def snapshot(self):
        with self.lock:
            rows = list(self.rows)
        return {
            "type": "init", "config": self.cfg, "rows": rows,
            "console": list(self.console), "status": self.status,
            "sweep": self.sweep, "simulate": SIMULATE,
        }

    # -- device I/O --------------------------------------------------------
    def send(self, text):
        if not self.link:
            raise RuntimeError("No device link")
        self.link.send(text)
        self.log("tx", text)


hub = Hub()


# ---------------------------------------------------------------------------
# Serial link
# ---------------------------------------------------------------------------
class SerialLink(threading.Thread):
    PROBE_INTERVAL = 0.5
    NO_RESPONSE_TIMEOUT = 5.0

    def __init__(self, hub):
        super().__init__(daemon=True, name="serial")
        self.hub = hub
        self.ser = None
        self.wlock = threading.Lock()
        self.wake = threading.Event()
        self.wants_connection = threading.Event()
        self.reopen = threading.Event()
        self.stopping = threading.Event()
        self.verified = False

    def request_connect(self):
        self.wants_connection.set()
        self.wake.set()

    def request_disconnect(self):
        self.wants_connection.clear()
        self.wake.set()

    def request_reopen(self):
        if self.wants_connection.is_set():
            self.reopen.set()
            self.wake.set()

    def send(self, text):
        eol = LINE_ENDINGS.get(self.hub.cfg["serial"].get("line_ending", "lf"), "\n")
        payload = (text + eol).encode("ascii", "replace")
        with self.wlock:
            if not self.verified:
                raise RuntimeError("PCB is not verified; connect first")
            if not self.ser or not self.ser.is_open:
                raise RuntimeError("Serial port not connected")
            try:
                self._write(self.ser, payload)
            except (serial.SerialException, OSError) as e:
                raise RuntimeError(f"Serial write failed: {e}")

    @staticmethod
    def _write(connection, payload):
        written = connection.write(payload)
        connection.flush()
        if written != len(payload):
            raise OSError(f"Short UART write: {written} of {len(payload)} bytes")

    def run(self):
        while not self.stopping.is_set():
            if not self.wants_connection.is_set():
                self.wake.wait(0.25)
                self.wake.clear()
                if not self.wants_connection.is_set():
                    self.hub.set_status(False)
                    continue
            self._connect()

    def _connect(self):
        self.reopen.clear()
        cfg = self.hub.cfg["serial"]
        port, baud = cfg["port"], int(cfg["baud"])
        ser = None
        error = ""
        self.hub.set_status(False, port, connecting=True)
        self.hub.log("sys", f"Opening UART {port} at {baud} baud (8N1)")
        try:
            ser = serial.Serial(
                port=port,
                baudrate=baud,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.1,
                write_timeout=1,
                xonxoff=False,
                rtscts=False,
                dsrdtr=False,
            )
            with self.wlock:
                self.ser = ser

            self.hub.set_status(False, f"{port} @ {baud}", listening=True)
            self.hub.log("sys", f"UART open; listening for device output on {port}")
            self.verified = False
            next_probe = 0.0
            no_response_deadline = time.monotonic() + self.NO_RESPONSE_TIMEOUT
            no_response_reported = False
            while self.wants_connection.is_set() and not self.stopping.is_set() and not self.reopen.is_set():
                now = time.monotonic()
                if not self.verified and now >= next_probe:
                    payload = b"MODE,GET\r\n"
                    with self.wlock:
                        self._write(ser, payload)
                    byte_list = " ".join(f"{byte:02X}" for byte in payload)
                    self.hub.log("tx", f"MODE,GET ({len(payload)} bytes: {byte_list})")
                    interval = 2.0 if no_response_reported else self.PROBE_INTERVAL
                    next_probe = now + interval

                response = ser.readline()
                if response:
                    line = response.decode("utf-8", "replace").strip()
                    if line:
                        self.hub.on_line(line)
                        if "Current mode:" in line:
                            if not self.verified:
                                self.verified = True
                                self.hub.set_status(True, f"{port} @ {baud}", listening=True)
                                self.hub.log("sys", "PCB verified")
                if not self.verified and not no_response_reported and now >= no_response_deadline:
                    message = "No response from the expected measurement device; still listening"
                    self.hub.set_status(False, f"{port} @ {baud}", message, listening=True)
                    self.hub.log("sys", message)
                    no_response_reported = True
        except (serial.SerialException, OSError, ValueError) as e:
            error = str(e).split("\n")[0]
        finally:
            with self.wlock:
                self.verified = False
                self.ser = None
                if ser is not None:
                    try:
                        if ser.is_open:
                            ser.close()
                    except (serial.SerialException, OSError) as e:
                        self.hub.log("sys", f"Error closing serial port: {e}")

            reconnect = self.reopen.is_set() and self.wants_connection.is_set()
            self.reopen.clear()
            if reconnect and not self.stopping.is_set():
                self.hub.set_status(False, port, connecting=True)
            else:
                self.hub.set_status(False, port, error)
                if error:
                    self.hub.log("sys", error)
                self.wants_connection.clear()


# ---------------------------------------------------------------------------
# Simulator (IMPEDANCE_SIM=1): fake device answering "S,start,end,step"
# ---------------------------------------------------------------------------
class SimLink(threading.Thread):
    def __init__(self, hub):
        super().__init__(daemon=True, name="sim")
        self.hub = hub
        self.job = None
        self.cancel = threading.Event()
        self.wake = threading.Event()
        self.reopen = threading.Event()

    def send(self, text):
        parts = text.strip().split(",")
        cmds = self.hub.cfg["commands"]
        if parts[0] == cmds["stop"]:
            self.cancel.set()
        elif parts[0] == cmds["sweep"] and len(parts) == 4:
            self.cancel.set()
            self.job = tuple(int(p) for p in parts[1:])
            self.wake.set()

    def run(self):
        self.hub.set_status(True, "SIMULATOR")
        while True:
            self.wake.wait()
            self.wake.clear()
            self.cancel.clear()
            start, end, step = self.job
            f = start
            while f <= end and not self.cancel.is_set():
                w = 2 * math.pi * f
                rs, rp, c = 15.0, 40.0, 220e-9      # Rs + (Rp || C)
                z = rs + rp / (1 + 1j * w * rp * c)
                mag, ph = 20 * math.log10(abs(z)), math.degrees(math.atan2(z.imag, z.real))
                line = f"{f},{mag:.2f},{ph:.2f},2165,3605,0,0"
                self.hub.on_line(line)
                f += step
                time.sleep(0.04)


# ---------------------------------------------------------------------------
# USB handling
# ---------------------------------------------------------------------------
def _lsblk():
    for cols in ("NAME,PATH,MOUNTPOINTS,LABEL,SIZE,FSTYPE,RM,HOTPLUG,TRAN,TYPE",
                 "NAME,PATH,MOUNTPOINT,LABEL,SIZE,FSTYPE,RM,HOTPLUG,TRAN,TYPE"):
        r = subprocess.run(["lsblk", "-J", "-b", "-o", cols],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            return json.loads(r.stdout).get("blockdevices", [])
    return []


def list_usb():
    drives = []

    def truthy(v):
        return v in (True, 1, "1", "true")

    def walk(node, removable, parent):
        removable = removable or truthy(node.get("rm")) or truthy(node.get("hotplug")) \
            or node.get("tran") == "usb"
        mps = node.get("mountpoints") or [node.get("mountpoint")]
        mp = next((m for m in mps if m), None)
        if removable and node.get("fstype") and node.get("type") in ("part", "disk"):
            drives.append({
                "device": node["path"], "label": node.get("label") or node["name"],
                "size": int(node.get("size") or 0), "fstype": node["fstype"],
                "mountpoint": mp, "parent": parent,
            })
        for ch in node.get("children") or []:
            walk(ch, removable, node["path"])

    for dev in _lsblk():
        walk(dev, False, None)
    return drives


def mount_if_needed(drive):
    if drive["mountpoint"]:
        return drive["mountpoint"]
    r = subprocess.run(["udisksctl", "mount", "-b", drive["device"]],
                       capture_output=True, text=True, timeout=20)
    m = re.search(r" at (.+?)\.?\s*$", r.stdout.strip())
    if r.returncode != 0 or not m:
        raise HTTPException(500, "Could not mount the drive: " + (r.stderr.strip() or r.stdout.strip()))
    return m.group(1)


def csv_bytes_rows(cfg, rows):
    cols = cfg["columns"]
    names = cols + ["z_real", "z_imag"]
    try:
        mi = cols.index(cfg["plot"]["mag"])
        pi = cols.index(cfg["plot"]["phase"])
    except ValueError:
        mi = pi = None
    deg = cfg["plot"].get("phase_unit", "deg") != "rad"
    out = []
    for r in rows:
        extra = []
        if mi is not None:
            ph = math.radians(r[pi]) if deg else r[pi]
            # magnitude in dB vs. a reference -> linear ratio (relative units, not ohms)
            lin = 10 ** (r[mi] / 20.0) if cfg["plot"].get("mag_db") else r[mi]
            extra = [lin * math.cos(ph), lin * math.sin(ph)]
        out.append([("%g" % v) for v in r] + [("%.6g" % v) for v in extra])
    return names, out


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app):
    hub.loop = asyncio.get_running_loop()
    if SIMULATE or serial is None:
        hub.link = SimLink(hub)
        if serial is None and not SIMULATE:
            print("pyserial not installed - running simulator")
    else:
        hub.link = SerialLink(hub)
    hub.link.start()
    yield
    if isinstance(hub.link, SerialLink):
        hub.link.stopping.set()
        hub.link.wake.set()


app = FastAPI(lifespan=lifespan)


class SweepReq(BaseModel):
    start: int
    end: int
    step: int


class SendReq(BaseModel):
    line: str


class ExportReq(BaseModel):
    device: str


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    hub.clients.add(ws)
    try:
        await ws.send_text(json.dumps(hub.snapshot()))
        while True:
            await ws.receive_text()      # keep-alive; client sends nothing important
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        hub.clients.discard(ws)


@app.post("/api/connect")
def api_connect():
    if isinstance(hub.link, SerialLink):
        hub.link.request_connect()
    return {"ok": True}


@app.post("/api/disconnect")
def api_disconnect():
    if isinstance(hub.link, SerialLink):
        hub.link.request_disconnect()
    return {"ok": True}


@app.post("/api/sweep")
def api_sweep(req: SweepReq):
    if req.start < 1 or req.end <= req.start or req.step < 1:
        raise HTTPException(400, "Need 1 <= start < end and step >= 1")
    n = (req.end - req.start) // req.step + 1
    if n > MAX_POINTS:
        raise HTTPException(400, f"Too many points ({n}); max {MAX_POINTS}")
    hub.clear_rows()
    hub.sweep = {"start": req.start, "end": req.end, "step": req.step,
                 "expected": n, "running": True}
    try:
        hub.send(f"{hub.cfg['commands']['sweep']},{req.start},{req.end},{req.step}")
    except RuntimeError as e:
        hub.sweep = None
        raise HTTPException(503, str(e))
    hub.emit({"type": "sweep", "sweep": hub.sweep})
    return {"ok": True, "expected": n}


@app.post("/api/stop")
def api_stop():
    try:
        hub.send(hub.cfg["commands"]["stop"])
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    if hub.sweep:
        hub.sweep["running"] = False
        hub.emit({"type": "sweep", "sweep": hub.sweep})
    return {"ok": True}


@app.post("/api/send")
def api_send(req: SendReq):
    line = req.line.strip()
    if not line:
        raise HTTPException(400, "Empty command")
    try:
        hub.send(line)
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    return {"ok": True}


@app.post("/api/clear")
def api_clear():
    hub.clear_rows()
    hub.sweep = None
    hub.emit({"type": "sweep", "sweep": None})
    return {"ok": True}


@app.get("/api/ports")
def api_ports():
    ports = []
    if serial is not None:
        ports = [p.device for p in serial.tools.list_ports.comports()]
    for extra in ("/dev/ttyAMA0", "/dev/ttyAMA2", "/dev/serial0", "/dev/ttyAMA10"):
        if os.path.exists(extra) and extra not in ports:
            ports.append(extra)
    return sorted(set(ports))


@app.post("/api/config")
def api_config(new: dict):
    cfg = copy.deepcopy(hub.cfg)
    if "serial" in new:
        s = new["serial"]
        if "port" in s:
            cfg["serial"]["port"] = str(s["port"])
        if "baud" in s:
            cfg["serial"]["baud"] = int(s["baud"])
        if s.get("line_ending") in LINE_ENDINGS:
            cfg["serial"]["line_ending"] = s["line_ending"]
    if "columns" in new:
        cols = [str(c).strip() for c in new["columns"] if str(c).strip()]
        if not cols:
            raise HTTPException(400, "Need at least one column")
        cfg["columns"] = cols
    if "plot" in new:
        cfg["plot"].update({k: v for k, v in new["plot"].items() if k in cfg["plot"]})
    if "commands" in new:
        cfg["commands"].update({k: str(v) for k, v in new["commands"].items() if k in cfg["commands"]})
    for key in ("freq", "mag", "phase"):
        if cfg["plot"][key] not in cfg["columns"]:
            raise HTTPException(400, f"Plot column '{cfg['plot'][key]}' is not in the column list")
    if cfg["plot"]["phase_unit"] not in ("deg", "rad"):
        raise HTTPException(400, "phase_unit must be deg or rad")

    serial_changed = cfg["serial"] != hub.cfg["serial"]
    cols_changed = cfg["columns"] != hub.cfg["columns"]
    hub.cfg = cfg
    try:
        save_config(cfg)
    except OSError as e:
        raise HTTPException(500, f"Could not save config: {e}")
    if cols_changed:
        hub.clear_rows()
    if serial_changed and isinstance(hub.link, SerialLink):
        hub.link.request_reopen()
    hub.emit({"type": "config", "config": cfg})
    return cfg


@app.get("/api/usb")
def api_usb():
    return list_usb()


@app.post("/api/export")
def api_export(req: ExportReq):
    drive = next((d for d in list_usb() if d["device"] == req.device), None)
    if not drive:
        raise HTTPException(404, "USB drive not found - was it removed?")
    with hub.lock:
        rows = list(hub.rows)
    if not rows:
        raise HTTPException(400, "No data to save yet")
    mp = mount_if_needed(drive)
    name = "impedance_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S") + ".csv"
    path = Path(mp) / name
    names, out = csv_bytes_rows(hub.cfg, rows)
    try:
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(names)
            w.writerows(out)
            f.flush()
            os.fsync(f.fileno())
    except OSError as e:
        raise HTTPException(500, f"Could not write to the drive: {e}")
    hub.log("sys", f"Saved {len(rows)} rows to {path}")
    return {"path": str(path), "rows": len(rows)}


@app.get("/api/export.csv")
def api_export_csv():
    """Download the current data as CSV (for phones/laptops connected over Wi-Fi)."""
    with hub.lock:
        rows = list(hub.rows)
    if not rows:
        raise HTTPException(400, "No data to download yet")
    names, out = csv_bytes_rows(hub.cfg, rows)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(names)
    w.writerows(out)
    fname = "impedance_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S") + ".csv"
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@app.post("/api/eject")
def api_eject(req: ExportReq):
    drive = next((d for d in list_usb() if d["device"] == req.device), None)
    if not drive:
        raise HTTPException(404, "USB drive not found")
    subprocess.run(["sync"], timeout=30)
    if drive["mountpoint"]:
        r = subprocess.run(["udisksctl", "unmount", "-b", drive["device"]],
                           capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            raise HTTPException(500, "Unmount failed: " + (r.stderr.strip() or "device busy"))
    if drive.get("parent"):
        subprocess.run(["udisksctl", "power-off", "-b", drive["parent"]],
                       capture_output=True, text=True, timeout=20)
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html", headers={"Cache-Control": "no-store"})


app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
