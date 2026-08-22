#!/usr/bin/env python3
"""
ds4bridge daemon — emulates a DualShock 4 over Bluetooth so iOS accepts it as
a real GCController (confirmed working with the DJI Ronin app's Game
Controller feature), and exposes a small local Unix-socket control interface
so other processes on the same machine can drive it.

Run as root (needs raw L2CAP sockets + `hciconfig`). Meant to run continuously
as a systemd service — see systemd/ds4bridge.service. Other code should not
import this module directly; talk to it through ds4bridge.client.DS4Bridge.
"""
import os
import sys
import json
import time
import socket
import signal
import logging
import threading
import subprocess

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

from . import protocol as proto

ADAPTER_IFACE = "hci0"
ADAPTER_PATH = "/org/bluez/" + ADAPTER_IFACE
AGENT_PATH = "/ds4bridge/agent"
PROFILE_PATH = "/ds4bridge/profile"

REPORT_HZ = 60.0
SOCK_PATH = os.environ.get("DS4BRIDGE_SOCK", "/run/ds4bridge/control.sock")

SOL_BLUETOOTH = 274
BT_SECURITY = 4
BT_SECURITY_MEDIUM = 2

log = logging.getLogger("ds4bridge")


def run(cmd):
    log.debug("$ %s", " ".join(cmd))
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if out.returncode != 0:
            log.warning("%s -> rc=%s stderr=%s", cmd, out.returncode, out.stderr.strip())
        return out.returncode == 0
    except Exception:
        log.exception("command failed: %s", cmd)
        return False


# ---------------------------------------------------------------------------
# BlueZ agent (auto-accept pairing, like a controller with no screen/keys)
# and profile (HID service registration / SDP).
# ---------------------------------------------------------------------------
class Agent(dbus.service.Object):
    @dbus.service.method("org.bluez.Agent1", in_signature="", out_signature="")
    def Release(self):
        pass

    @dbus.service.method("org.bluez.Agent1", in_signature="os", out_signature="")
    def AuthorizeService(self, device, uuid):
        return

    @dbus.service.method("org.bluez.Agent1", in_signature="o", out_signature="s")
    def RequestPinCode(self, device):
        return "0000"

    @dbus.service.method("org.bluez.Agent1", in_signature="o", out_signature="u")
    def RequestPasskey(self, device):
        return dbus.UInt32(0)

    @dbus.service.method("org.bluez.Agent1", in_signature="ouq", out_signature="")
    def DisplayPasskey(self, device, passkey, entered):
        pass

    @dbus.service.method("org.bluez.Agent1", in_signature="os", out_signature="")
    def DisplayPinCode(self, device, pincode):
        pass

    @dbus.service.method("org.bluez.Agent1", in_signature="ou", out_signature="")
    def RequestConfirmation(self, device, passkey):
        return

    @dbus.service.method("org.bluez.Agent1", in_signature="o", out_signature="")
    def RequestAuthorization(self, device):
        return

    @dbus.service.method("org.bluez.Agent1", in_signature="", out_signature="")
    def Cancel(self):
        pass


class Profile(dbus.service.Object):
    @dbus.service.method("org.bluez.Profile1", in_signature="", out_signature="")
    def Release(self):
        log.info("profile released")

    @dbus.service.method("org.bluez.Profile1", in_signature="oha{sv}", out_signature="")
    def NewConnection(self, path, fd, props):
        log.debug("profile NewConnection %s", path)

    @dbus.service.method("org.bluez.Profile1", in_signature="o", out_signature="")
    def RequestDisconnection(self, path):
        log.debug("profile RequestDisconnection %s", path)


def setup_adapter(bus):
    props = dbus.Interface(bus.get_object("org.bluez", ADAPTER_PATH),
                            "org.freedesktop.DBus.Properties")

    def setp(name, value):
        try:
            props.Set("org.bluez.Adapter1", name, value)
        except Exception:
            log.exception("failed to set adapter.%s", name)

    setp("Powered", dbus.Boolean(True))
    setp("Alias", dbus.String(proto.DEV_NAME))
    setp("Pairable", dbus.Boolean(True))
    setp("PairableTimeout", dbus.UInt32(0))
    setp("DiscoverableTimeout", dbus.UInt32(0))

    address = str(props.Get("org.bluez.Adapter1", "Address"))
    run(["hciconfig", ADAPTER_IFACE, "class", proto.DEV_CLASS])
    run(["hciconfig", ADAPTER_IFACE, "sspmode", "1"])
    run(["hciconfig", ADAPTER_IFACE, "piscan"])

    try:
        with open("/etc/bluetooth/main.conf") as f:
            has_did = any(
                ln.strip().lower().startswith("deviceid") and not ln.lstrip().startswith("#")
                for ln in f
            )
        if not has_did:
            log.warning(
                "No active 'DeviceID = usb:%04x:%04x:%04x' under [General] in "
                "/etc/bluetooth/main.conf -- iOS will NOT recognize this as a "
                "DualShock 4. See README.", proto.VID, proto.PID, proto.DEV_VER,
            )
    except OSError:
        log.warning("could not read /etc/bluetooth/main.conf to verify DeviceID")

    return address


def reassert_identity(bus):
    # BlueZ can recompute class-of-device when a service is registered, so set
    # it again right before going discoverable.
    run(["hciconfig", ADAPTER_IFACE, "class", proto.DEV_CLASS])
    props = dbus.Interface(bus.get_object("org.bluez", ADAPTER_PATH),
                            "org.freedesktop.DBus.Properties")
    try:
        props.Set("org.bluez.Adapter1", "Discoverable", dbus.Boolean(True))
    except Exception:
        log.exception("failed to set Discoverable")
    run(["hciconfig", ADAPTER_IFACE, "class", proto.DEV_CLASS])


# ---------------------------------------------------------------------------
# Bridge: controller state + Bluetooth HID link + local control socket
# ---------------------------------------------------------------------------
class Bridge:
    def __init__(self):
        self.state = proto.ReportState()
        self.lock = threading.Lock()
        self.connected = threading.Event()   # phone HID link currently up
        self.full_mode = False
        self._clients = 0
        self._clients_lock = threading.Lock()

    # ---- Bluetooth HID link ----

    def bt_accept_loop(self, address):
        def mk(psm):
            s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            except OSError:
                pass
            try:
                s.setsockopt(SOL_BLUETOOTH, BT_SECURITY, BT_SECURITY_MEDIUM)
            except OSError:
                log.debug("BT_SECURITY not settable on psm 0x%02x", psm)
            try:
                s.bind((address, psm))
            except OSError:
                log.warning("bind on %s failed, retrying on any address", address)
                s.bind(("00:00:00:00:00:00", psm))
            s.listen(1)
            return s

        sctrl = mk(proto.P_CTRL)
        sintr = mk(proto.P_INTR)
        log.info("listening for the iPhone on L2CAP PSM 0x11 / 0x13")

        while True:
            ctrl, cinfo = sctrl.accept()
            log.info("HID control connected: %s", cinfo)
            intr, iinfo = sintr.accept()
            log.info("HID interrupt connected: %s", iinfo)

            self.full_mode = False
            self.connected.set()

            t_ctrl = threading.Thread(target=self._control_loop, args=(ctrl,), daemon=True)
            t_intr = threading.Thread(target=self._interrupt_sender, args=(intr,), daemon=True)
            t_ctrl.start()
            t_intr.start()
            t_ctrl.join()   # returns when the control channel drops

            self.connected.clear()
            for s in (ctrl, intr):
                try:
                    s.close()
                except OSError:
                    pass
            log.info("iPhone disconnected; waiting for reconnect")

    def _control_loop(self, sock):
        while True:
            try:
                data = sock.recv(1024)
            except OSError:
                break
            if not data:
                break
            hdr = data[0]
            ttype, param = (hdr >> 4) & 0xF, hdr & 0xF

            if ttype == 0x4:  # GET_REPORT
                rtype, rid = param & 0x03, (data[1] if len(data) > 1 else 0)
                body = None
                if rtype == 3:
                    body = proto.feature_response(rid)
                    if rid == 0x02 and not self.full_mode:
                        self.full_mode = True
                        log.info("DS4 driver active on host (calibration read) "
                                 "-- sending full input reports")
                elif rtype == 1:
                    with self.lock:
                        body = bytes([rid]) + self.state.payload9()
                if body is None:
                    try:
                        sock.send(bytes([0x01]))   # HANDSHAKE: not ready/err
                    except OSError:
                        pass
                else:
                    try:
                        sock.send(bytes([0xA0 | rtype]) + body)
                    except OSError:
                        pass

            elif ttype == 0x5:  # SET_REPORT
                try:
                    sock.send(bytes([0x00]))       # HANDSHAKE: success
                except OSError:
                    pass

            elif ttype == 0x6:  # GET_PROTOCOL
                try:
                    sock.send(bytes([0xA0, 0x01]))
                except OSError:
                    pass

            elif ttype == 0x7:  # SET_PROTOCOL
                try:
                    sock.send(bytes([0x00]))
                except OSError:
                    pass
            # ttype 0x1 (HID_CONTROL: suspend/unplug) -> nothing to do

    def _interrupt_sender(self, sock):
        period = 1.0 / REPORT_HZ
        while self.connected.is_set():
            with self.lock:
                pkt = self.state.encode()
            try:
                sock.send(pkt)
            except OSError:
                break
            time.sleep(period)

    # ---- state mutation (called from control-socket client threads) ----

    def apply_axis(self, name, raw_value):
        raw_value = max(0, min(255, int(raw_value)))
        with self.lock:
            setattr(self.state, name, raw_value)

    def apply_button(self, name, pressed):
        bit = proto.BUTTON_BITS[name]
        with self.lock:
            if pressed:
                self.state.buttons |= bit
            else:
                self.state.buttons &= ~bit

    def reset(self):
        with self.lock:
            self.state.lx = self.state.ly = self.state.rx = self.state.ry = 128
            self.state.buttons = 0

    # ---- local control socket ----

    def control_server(self, sock_path):
        d = os.path.dirname(sock_path)
        if d:
            os.makedirs(d, exist_ok=True)
        try:
            os.unlink(sock_path)
        except FileNotFoundError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(sock_path)
        os.chmod(sock_path, 0o666)   # any local user/process may drive the pad
        srv.listen(8)
        log.info("control socket listening at %s", sock_path)
        while True:
            conn, _ = srv.accept()
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn):
        with self._clients_lock:
            self._clients += 1
        buf = b""
        try:
            conn.settimeout(30.0)
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    try:
                        self._handle_cmd(conn, json.loads(line))
                    except Exception:
                        log.exception("bad command from client: %r", line)
        except OSError:
            pass
        finally:
            conn.close()
            with self._clients_lock:
                self._clients -= 1
                if self._clients == 0:
                    log.info("last control client disconnected -- centering controller")
                    self.reset()

    def _handle_cmd(self, conn, cmd):
        if "ping" in cmd:
            conn.sendall(b'{"ok":true}\n')
        elif "axis" in cmd:
            self.apply_axis(cmd["axis"], cmd["value"])
        elif "button" in cmd:
            self.apply_button(cmd["button"], bool(cmd["state"]))
        elif cmd.get("reset"):
            self.reset()


def main():
    logging.basicConfig(
        level=logging.DEBUG if "-v" in sys.argv else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
    )
    if os.geteuid() != 0:
        log.error("ds4bridge must run as root (raw L2CAP sockets + hciconfig)")
        sys.exit(1)

    DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()

    Agent(bus, AGENT_PATH)
    am = dbus.Interface(bus.get_object("org.bluez", "/org/bluez"), "org.bluez.AgentManager1")
    am.RegisterAgent(AGENT_PATH, "NoInputNoOutput")
    am.RequestDefaultAgent(AGENT_PATH)

    address = setup_adapter(bus)

    Profile(bus, PROFILE_PATH)
    pm = dbus.Interface(bus.get_object("org.bluez", "/org/bluez"), "org.bluez.ProfileManager1")
    opts = {
        "Role": "server",
        "RequireAuthentication": dbus.Boolean(False),
        "RequireAuthorization": dbus.Boolean(False),
        "AutoConnect": dbus.Boolean(True),
        "ServiceRecord": proto.build_sdp_record(proto.DS4_DESCRIPTOR),
    }
    try:
        pm.RegisterProfile(PROFILE_PATH, "00001124-0000-1000-8000-00805f9b34fb", opts)
    except Exception:
        log.exception("RegisterProfile failed")

    reassert_identity(bus)

    bridge = Bridge()
    threading.Thread(target=bridge.bt_accept_loop, args=(address,), daemon=True).start()
    threading.Thread(target=bridge.control_server, args=(SOCK_PATH,), daemon=True).start()

    log.info("ds4bridge ready -- pair 'DUALSHOCK 4 Wireless Controller' from the iPhone")

    loop = GLib.MainLoop()

    def stop(*_):
        log.info("shutting down")
        loop.quit()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    loop.run()


if __name__ == "__main__":
    main()
