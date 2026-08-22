# ds4bridge — LLM usage guide

ds4bridge emulates a Sony DualShock 4 over Bluetooth so iOS accepts it as a
real `GCController` (confirmed working on iOS 26.5.2 with the DJI Ronin app's
Game Controller feature). A daemon owns the Bluetooth link and runs as a
systemd service on the Pi; your code drives it through the `DS4Bridge`
client, which talks to the daemon over a local Unix socket. The client is
stdlib-only — no Bluetooth/D-Bus dependency, safe to import anywhere on the
same machine.

## Supported inputs (exactly 8, nothing else)

- Axes: `ls_x`, `ls_y`, `rs_x`, `rs_y` — left/right stick X/Y, range `-1.0..1.0`, `0.0` = center
- Buttons: `cross`, `circle`, `triangle`, `square` — press/release only

There is no D-pad, no shoulder/trigger buttons, no PS/touchpad, no motion
sensing. Axis-to-gimbal-function mapping (pan/tilt/roll/etc.) is configured
inside the DJI Ronin app's Game Controller settings, not in this library.

## Minimal example

```python
from ds4bridge import DS4Bridge

with DS4Bridge() as pad:
    pad.set_axis("ls_x", 1.0)      # full right, holds until changed
    pad.center_axis("ls_x")
    pad.tap("cross")                # quick press+release
    pad.hold("circle", 1.0)         # press, wait 1s, release
    pad.ramp_axis("ls_x", to_value=1.0, duration=2.0)  # smooth pan over 2s
```

## API (`ds4bridge.DS4Bridge`)

- `DS4Bridge(sock_path="/run/ds4bridge/control.sock")` — construct
- `.connect()` / use as a context manager (`with DS4Bridge() as pad:`) —
  raises `DS4BridgeError` immediately if the daemon isn't reachable; never hangs
- `.set_axis(axis, value)` — clamps to `[-1, 1]`, sends immediately, non-blocking
- `.center_axis(axis)` / `.center_all()` — `center_all()` also releases all buttons
- `.pulse_axis(axis, value, duration)` — **blocking**: snap to value, hold, return to center
- `.ramp_axis(axis, to_value, duration, from_value=0.0)` — **blocking**: linear ramp, smooth move
- `.press(button)` / `.release(button)` — non-blocking
- `.tap(button, duration=0.08)` / `.hold(button, duration)` — **blocking**

"Blocking" means the calling script sleeps via `time.sleep`; the daemon keeps
streaming reports to the phone at 60 Hz regardless, so multiple scripts or a
sequence of calls compose fine.

## Safety behavior

When the last connected control client disconnects (including a crash), the
daemon auto-centers all axes and releases all buttons. This is a fail-safe
for a device that can physically move a gimbal — do not rely on it as a
normal stop mechanism; explicitly `center_all()` when a sequence finishes.

## Operating this

- Daemon must be running: `systemctl status ds4bridge`
- Logs: `journalctl -u ds4bridge -f`
- The iPhone must be paired to **"DUALSHOCK 4 Wireless Controller"** via
  Settings → Bluetooth. iOS caches the HID descriptor from first pairing —
  if a device was ever paired under a different/generic name, **Forget** it
  on the phone and re-pair.
- Only one iPhone can be connected at a time (matches real DS4 behavior).

## Do not

- Do not add new axes/buttons without also updating the report encoding in
  `ds4bridge/protocol.py::ReportState.encode()`. The report is a fixed-format
  DS4 HID frame with a CRC-32 over specific byte offsets; changing the layout
  without updating the CRC coverage will make iOS silently drop all input
  again (this exact failure mode took significant reverse-engineering to
  diagnose the first time — see README "How this works" for why).
- Do not run more than one `ds4bridge.daemon` process at a time — they will
  fight over the same Bluetooth adapter and L2CAP ports (17/19).
- Do not import `ds4bridge.daemon` from application code — it requires root
  and Bluetooth hardware access. Only `ds4bridge.client` (re-exported as
  `ds4bridge.DS4Bridge`) is meant to be imported by other scripts.
