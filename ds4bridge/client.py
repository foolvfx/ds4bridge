"""
Thin, fast client for the ds4bridge daemon's control socket.

Stdlib only -- no dbus/gi/Bluetooth dependencies here. This module is safe to
import from any Python on the same machine as the daemon; it just writes
small JSON commands to a Unix socket the daemon owns.
"""
import json
import socket
import time

DEFAULT_SOCK_PATH = "/run/ds4bridge/control.sock"

AXES = ("ls_x", "ls_y", "rs_x", "rs_y")
BUTTONS = ("cross", "circle", "triangle", "square")

_AXIS_MAP = {"ls_x": "lx", "ls_y": "ly", "rs_x": "rx", "rs_y": "ry"}


class DS4BridgeError(RuntimeError):
    pass


class DS4Bridge:
    """Drive the emulated DualShock 4 that ds4bridge's daemon presents.

    Usage:
        with DS4Bridge() as pad:
            pad.set_axis("ls_x", 1.0)
            pad.tap("cross")
    """

    def __init__(self, sock_path: str = DEFAULT_SOCK_PATH, timeout: float = 2.0):
        self.sock_path = sock_path
        self.timeout = timeout
        self._sock = None

    # ---- connection ----

    def connect(self) -> "DS4Bridge":
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        try:
            s.connect(self.sock_path)
        except OSError as e:
            raise DS4BridgeError(
                f"can't reach ds4bridge daemon at {self.sock_path}: {e}. "
                "Is the service running? (systemctl status ds4bridge)"
            ) from e
        self._sock = s
        self._send({"ping": True})
        reply = self._recv_line()
        if not reply or not reply.get("ok"):
            self.close()
            raise DS4BridgeError("daemon did not respond to ping")
        return self

    def __enter__(self) -> "DS4Bridge":
        return self.connect()

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _send(self, obj):
        if self._sock is None:
            raise DS4BridgeError("not connected -- call connect() first")
        try:
            self._sock.sendall((json.dumps(obj) + "\n").encode())
        except OSError as e:
            raise DS4BridgeError(f"lost connection to daemon: {e}") from e

    def _recv_line(self):
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = self._sock.recv(256)
            if not chunk:
                return None
            buf += chunk
        return json.loads(buf.decode())

    # ---- axes: ls_x, ls_y, rs_x, rs_y ; value in [-1.0, 1.0], 0.0 = center ----

    def set_axis(self, axis: str, value: float):
        """Set an axis immediately. Non-blocking. Stays until changed."""
        if axis not in _AXIS_MAP:
            raise ValueError(f"unknown axis {axis!r}, expected one of {AXES}")
        value = max(-1.0, min(1.0, value))
        raw = int(round(128 + value * 127))
        self._send({"axis": _AXIS_MAP[axis], "value": raw})

    def center_axis(self, axis: str):
        self.set_axis(axis, 0.0)

    def center_all(self):
        """Center all axes and release all buttons. Non-blocking."""
        self._send({"reset": True})

    def pulse_axis(self, axis: str, value: float, duration: float):
        """Snap an axis to `value`, hold for `duration` seconds, return to
        center. Blocks the caller for `duration`."""
        self.set_axis(axis, value)
        time.sleep(duration)
        self.center_axis(axis)

    def ramp_axis(self, axis: str, to_value: float, duration: float,
                   from_value: float = 0.0, hz: float = 60.0):
        """Linearly ramp an axis from `from_value` to `to_value` over
        `duration` seconds, instead of snapping instantly -- useful for a
        smooth gimbal move. Blocks the caller for `duration`."""
        duration = max(duration, 0.0)
        if duration == 0:
            self.set_axis(axis, to_value)
            return
        steps = max(1, int(duration * hz))
        for i in range(1, steps + 1):
            v = from_value + (to_value - from_value) * (i / steps)
            self.set_axis(axis, v)
            time.sleep(duration / steps)

    # ---- buttons: cross, circle, triangle, square ----

    def press(self, button: str):
        if button not in BUTTONS:
            raise ValueError(f"unknown button {button!r}, expected one of {BUTTONS}")
        self._send({"button": button, "state": True})

    def release(self, button: str):
        if button not in BUTTONS:
            raise ValueError(f"unknown button {button!r}, expected one of {BUTTONS}")
        self._send({"button": button, "state": False})

    def tap(self, button: str, duration: float = 0.08):
        """Press and release. Blocks for `duration`."""
        self.press(button)
        time.sleep(duration)
        self.release(button)

    def hold(self, button: str, duration: float):
        """Press, wait `duration` seconds, release. Blocks for `duration`."""
        self.press(button)
        time.sleep(duration)
        self.release(button)
