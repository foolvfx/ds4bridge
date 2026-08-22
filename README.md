# ds4bridge

Emulates a Sony DualShock 4 controller over Bluetooth from a Raspberry Pi, so
an iPhone accepts it as a real game controller (`GCController`) — including
apps like the **DJI Ronin app's Game Controller feature**, which will not
accept a generic Bluetooth gamepad, only specific recognized controllers.

Confirmed working: iOS 26.5.2, Raspberry Pi 5 (8GB), Raspberry Pi OS
(Bookworm/Trixie, BlueZ 5.82). The DJI Ronin app recognizes the pad and
responds to stick input driving the gimbal.

A daemon on the Pi owns the Bluetooth link and streams input reports to the
phone continuously; your automation scripts drive it through a small Python
client that talks to the daemon over a local Unix socket. See
[LLM.md](LLM.md) for the API reference — this file covers setup and how it
works.

## What it exposes

Exactly 8 inputs, matching a real DS4's face buttons and sticks:

- Axes: left stick X/Y, right stick X/Y (`ls_x`, `ls_y`, `rs_x`, `rs_y`)
- Buttons: Cross, Circle, Triangle, Square

No D-pad, shoulders/triggers, PS/touchpad, or motion. Which axis controls
pan/tilt/roll on the gimbal is configured inside the Ronin app itself.

## Install (on the Pi)

```bash
git clone <this repo> ds4bridge-repo
cd ds4bridge-repo
sudo scripts/install.sh
```

This installs the daemon to `/opt/ds4bridge`, installs `python3-dbus` and
`python3-gi`, and registers it as a systemd service (`ds4bridge`).

**One manual step is required** (the installer will remind you): iOS only
recognizes a Sony DualShock 4 if the Pi's Bluetooth stack advertises the real
DS4 vendor/product ID. Edit `/etc/bluetooth/main.conf`, and under the
existing `[General]` section add:

```
DeviceID = usb:054c:05c4:0100
```

Then `sudo systemctl restart bluetooth` and `sudo systemctl restart ds4bridge`.

(This must go under `[General]` — BlueZ silently ignores a separate
`[DeviceID]` section.)

## Pair the iPhone

1. On the iPhone: **Settings → Bluetooth**.
2. Tap **"DUALSHOCK 4 Wireless Controller"** when it appears. Pairing
   auto-accepts (no PIN prompt).
3. Open the DJI Ronin app's Game Controller screen — it should show a
   controller connected.

If you ever paired an earlier/different version of this emulator, **Forget**
the device on the phone first — iOS caches the HID report descriptor from
first pairing, and a stale cached descriptor won't have the fix described
below.

## Using it

```python
from ds4bridge import DS4Bridge

with DS4Bridge() as pad:
    pad.ramp_axis("ls_x", to_value=1.0, duration=2.0)   # smooth pan right
    pad.tap("cross")
```

See [LLM.md](LLM.md) for the full API, or [examples/example_shot.py](examples/example_shot.py).

For manual testing against the running service:

```bash
python3 -m ds4bridge.cli
```

## Operating it

```bash
systemctl status ds4bridge     # is it running
journalctl -u ds4bridge -f     # live logs
sudo systemctl restart ds4bridge
```

## How this works (and why it took real reverse-engineering)

iOS's Game Controller framework only accepts specific recognized
controllers — MFi, Xbox Wireless, and DualShock 4/DualSense. A generic
Bluetooth HID gamepad pairs but is invisible to `GCController`-based apps.
Getting an emulated DS4 accepted required matching three independent things,
each of which silently breaks input in a different way if wrong:

1. **Bluetooth class of device + Device ID (VID/PID).** Set via
   `hciconfig ... class` and `/etc/bluetooth/main.conf`'s `DeviceID`. Without
   the correct Sony VID/PID (`054c:05c4`), iOS treats the pad as a generic
   HID device — it pairs, but iOS never loads its DualShock 4 driver, so
   no app sees any input at all.
2. **A correctly-formatted `0x11` Bluetooth input report with CRC-32.** Once
   iOS's DS4 driver activates (it signals this by reading feature report
   `0x02`, the IMU calibration report), it expects 79-byte reports
   (`0xA1` transport header + 74 data bytes + little-endian CRC-32, seeded
   with `0xA1` and covering everything before the CRC). `ds4bridge/protocol.py`
   implements this, verified byte-for-byte against the Linux kernel's
   `hid-playstation.c` driver.
3. **A HID report descriptor that actually declares report ID `0x11`.**
   This was the last, subtlest bug: a DualShock 4's *USB* descriptor only
   declares input report `0x01` — over Bluetooth, a real DS4 advertises a
   **different, Bluetooth-specific descriptor** that declares `0x11` as a
   77-byte input report. Advertise the USB descriptor instead (an easy
   mistake — it's the one you'll find first when researching the DS4 HID
   protocol) and iOS's HID layer has no declared length for report `0x11`,
   so it silently drops every input frame — while still showing the
   controller as "connected." This looked identical to a CRC or protocol
   bug and took directly comparing iOS's own CRC-valid output report
   against our encoder to rule out everything except the descriptor.
   `ds4bridge/protocol.py::DS4_DESCRIPTOR` is the correct 442-byte
   Bluetooth descriptor.

## Repo layout

```
ds4bridge/          the package
  protocol.py         DS4 identity, HID descriptor, SDP record, report encoding (stdlib only)
  daemon.py           owns the Bluetooth link + D-Bus setup; runs as the systemd service (needs root)
  client.py           DS4Bridge — what your scripts import (stdlib only, no root needed)
  cli.py              manual test tool: python3 -m ds4bridge.cli
systemd/ds4bridge.service
scripts/install.sh
examples/example_shot.py
LLM.md               concise API reference for coding agents
```

## Troubleshooting

- **iOS shows the pad connected but nothing responds** — almost always the
  cached-descriptor issue: Forget the device on the phone and re-pair.
- **`RegisterProfile failed ... AlreadyExists`** — a previous instance is
  still registered: `sudo systemctl restart bluetooth && sudo systemctl restart ds4bridge`.
- **`ModuleNotFoundError: dbus` / `gi`** — re-run `sudo scripts/install.sh`
  (or `sudo apt install -y python3-dbus python3-gi`).
- **`DS4BridgeError: can't reach ds4bridge daemon`** from a client script —
  the service isn't running; check `systemctl status ds4bridge`.
