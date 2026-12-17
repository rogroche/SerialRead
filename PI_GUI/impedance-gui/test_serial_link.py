import queue
import time
import unittest
from unittest.mock import patch

import server


class FakeSerial:
    def __init__(self, **settings):
        self.settings = settings
        self.is_open = True
        self.incoming = queue.Queue()
        self.writes = []

    def write(self, payload):
        self.writes.append(payload)
        return len(payload)

    def flush(self):
        pass

    def readline(self):
        try:
            return self.incoming.get(timeout=self.settings["timeout"])
        except queue.Empty:
            return b""

    def close(self):
        self.is_open = False


class SerialLinkTests(unittest.TestCase):
    def setUp(self):
        self.hub = server.Hub()
        self.hub.cfg["serial"] = {
            "port": "fake-uart",
            "baud": 115200,
            "line_ending": "lf",
        }
        self.serial = None
        self.serial_factory = patch.object(
            server.serial, "Serial", side_effect=self.open_serial
        )
        self.serial_factory.start()
        self.link = server.SerialLink(self.hub)
        self.link.PROBE_INTERVAL = 0.02
        self.link.NO_RESPONSE_TIMEOUT = 0.05
        self.link.start()
        self.link.request_connect()

    def tearDown(self):
        self.link.request_disconnect()
        self.link.join(timeout=1)
        self.serial_factory.stop()

    def open_serial(self, **settings):
        self.serial = FakeSerial(**settings)
        return self.serial

    def wait_for(self, predicate, timeout=1):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return predicate()

    def test_keeps_listening_and_accepts_a_late_device_response(self):
        self.assertTrue(
            self.wait_for(lambda: self.serial is not None and len(self.serial.writes) > 0)
        )
        self.assertTrue(
            self.wait_for(lambda: "still listening" in self.hub.status["error"])
        )

        self.assertTrue(self.serial.is_open)
        self.assertTrue(self.hub.status["listening"])
        self.assertFalse(self.hub.status["connected"])
        self.assertIn(b"MODE,GET\r\n", self.serial.writes)
        self.assertEqual(self.serial.settings["baudrate"], 115200)
        self.assertEqual(self.serial.settings["bytesize"], server.serial.EIGHTBITS)
        self.assertEqual(self.serial.settings["parity"], server.serial.PARITY_NONE)
        self.assertEqual(self.serial.settings["stopbits"], server.serial.STOPBITS_ONE)
        self.assertGreaterEqual(len(self.serial.writes), 2)

        self.serial.incoming.put(b"[INFO] Startup output\r\n")
        self.assertTrue(
            self.wait_for(
                lambda: any("Startup output" in entry["s"] for entry in self.hub.console)
            )
        )

        self.serial.incoming.put(b"[INFO] Current mode: MEASURE\r\n")
        self.assertTrue(self.wait_for(lambda: self.hub.status["connected"]))
        self.assertTrue(self.hub.status["listening"])
        self.assertEqual(self.hub.status["error"], "")

        self.link.request_disconnect()
        self.assertTrue(self.wait_for(lambda: not self.serial.is_open))
        self.assertFalse(self.hub.status["listening"])


if __name__ == "__main__":
    unittest.main()
