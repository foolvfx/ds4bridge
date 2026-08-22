"""
DS4 (DualShock 4) Bluetooth HID protocol: identity, report descriptor, SDP
record, and 0x11 input-report encoding.

This is the real DualShock 4 *Bluetooth* HID report descriptor (442 bytes) —
NOT the USB one. It declares input report 0x11 as 77 data bytes (0x95 0x4D),
which is what a DS4 actually sends over Bluetooth. A host given the USB
descriptor instead has no declared length for report 0x11 and silently drops
every input frame — confirmed against a real iPhone (iOS 26.5.2) during
development: pairing and identity worked with the USB descriptor, but no
input ever reached any app until this descriptor replaced it.

No dependencies beyond the standard library.
"""
import zlib

# ---------------------------------------------------------------------------
# Identity — what makes iOS treat this as a real DualShock 4
# ---------------------------------------------------------------------------
VID, PID, DEV_VER = 0x054C, 0x05C4, 0x0100   # Sony / DualShock 4 (CUH-ZCT1)
VID_SOURCE = 0x0002                           # 0x0002 = USB Implementer's Forum
DEV_NAME = "Wireless Controller"              # what a real DS4 calls itself over BT
DEV_CLASS = "0x002508"                        # Peripheral / Gamepad

# Also required, but set on the OS side, not here: /etc/bluetooth/main.conf
# under [General]:  DeviceID = usb:054c:05c4:0100  (see README).

P_CTRL = 0x11   # HID control L2CAP PSM
P_INTR = 0x13   # HID interrupt L2CAP PSM

# ---------------------------------------------------------------------------
# HID report descriptor (Bluetooth variant, 442 bytes)
# ---------------------------------------------------------------------------
DS4_DESC_HEX = """
05 01 09 05 a1 01 85 01 09 30 09 31 09 32 09 35 15 00 26 ff 00 75 08 95 04 81 02 09 39 15 00 25
07 75 04 95 01 81 42 05 09 19 01 29 0e 15 00 25 01 75 01 95 0e 81 02 75 06 95 01 81 01 05 01 09
33 09 34 15 00 26 ff 00 75 08 95 02 81 02 06 04 ff 85 02 09 24 95 24 b1 02 85 a3 09 25 95 30 b1
02 85 05 09 26 95 28 b1 02 85 06 09 27 95 34 b1 02 85 07 09 28 95 30 b1 02 85 08 09 29 95 2f b1
02 85 09 09 2a 95 13 b1 02 06 03 ff 85 03 09 21 95 26 b1 02 85 04 09 22 95 2e b1 02 85 f0 09 47
95 3f b1 02 85 f1 09 48 95 3f b1 02 85 f2 09 49 95 0f b1 02 06 00 ff 85 11 09 20 15 00 26 ff 00
75 08 95 4d 81 02 09 21 91 02 85 12 09 22 95 8d 81 02 09 23 91 02 85 13 09 24 95 cd 81 02 09 25
91 02 85 14 09 26 96 0d 01 81 02 09 27 91 02 85 15 09 28 96 4d 01 81 02 09 29 91 02 85 16 09 2a
96 8d 01 81 02 09 2b 91 02 85 17 09 2c 96 cd 01 81 02 09 2d 91 02 85 18 09 2e 96 0d 02 81 02 09
2f 91 02 85 19 09 30 96 22 02 81 02 09 31 91 02 06 80 ff 85 82 09 22 95 3f b1 02 85 83 09 23 b1
02 85 84 09 24 b1 02 85 90 09 30 b1 02 85 91 09 31 b1 02 85 92 09 32 b1 02 85 93 09 33 b1 02 85
94 09 34 b1 02 85 a0 09 40 b1 02 85 a4 09 44 b1 02 85 a7 09 45 b1 02 85 a8 09 45 b1 02 85 a9 09
45 b1 02 85 aa 09 45 b1 02 85 ab 09 45 b1 02 85 ac 09 45 b1 02 85 ad 09 45 b1 02 85 b3 09 45 b1
02 85 b4 09 46 b1 02 85 b5 09 47 b1 02 85 d0 09 40 b1 02 85 d4 09 44 b1 02 c0
"""
DS4_DESCRIPTOR = bytes.fromhex("".join(DS4_DESC_HEX.split()))
assert len(DS4_DESCRIPTOR) == 442

# report_id -> byte length of the DATA (excluding the report id itself), read
# off the Feature items (B1 02) in the descriptor above. Used to answer
# GET_REPORT with a correctly sized response.
FEATURE_LEN = {
    0x02: 36, 0xA3: 48, 0x05: 40, 0x06: 52, 0x07: 48, 0x08: 47, 0x09: 19,
    0x03: 38, 0x04: 46, 0xF0: 63, 0xF1: 63, 0xF2: 15, 0x82: 63, 0x83: 63,
    0x84: 63, 0x90: 63, 0x91: 63, 0x92: 63, 0x93: 63, 0x94: 63, 0xA0: 63,
    0xA4: 63, 0xA7: 63, 0xA8: 63, 0xA9: 63, 0xAA: 63, 0xAB: 63, 0xAC: 63,
    0xAD: 63, 0xB3: 63, 0xB4: 63, 0xB5: 63, 0xD0: 63, 0xD4: 63,
}

# Bit positions within the report's button byte (upper nibble). Lower nibble
# is the D-pad hat; we keep it neutral since the D-pad isn't exposed.
BUTTON_BITS = {"square": 0x10, "cross": 0x20, "circle": 0x40, "triangle": 0x80}
DPAD_NEUTRAL = 0x08

# ---------------------------------------------------------------------------
# SDP record
# ---------------------------------------------------------------------------
def build_sdp_record(descriptor: bytes) -> str:
    desc_hex = "".join("{:02X}".format(b) for b in descriptor)
    return """<?xml version="1.0" encoding="UTF-8" ?>
<record>
  <attribute id="0x0001">
    <sequence><uuid value="0x1124" /></sequence>
  </attribute>
  <attribute id="0x0004">
    <sequence>
      <sequence>
        <uuid value="0x0100" />
        <uint16 value="0x0011" />
      </sequence>
      <sequence>
        <uuid value="0x0011" />
      </sequence>
    </sequence>
  </attribute>
  <attribute id="0x0005">
    <sequence><uuid value="0x1002" /></sequence>
  </attribute>
  <attribute id="0x0006">
    <sequence>
      <uint16 value="0x656e" />
      <uint16 value="0x006a" />
      <uint16 value="0x0100" />
    </sequence>
  </attribute>
  <attribute id="0x0009">
    <sequence>
      <sequence>
        <uuid value="0x1124" />
        <uint16 value="0x0100" />
      </sequence>
    </sequence>
  </attribute>
  <attribute id="0x000d">
    <sequence>
      <sequence>
        <sequence>
          <uuid value="0x0100" />
          <uint16 value="0x0013" />
        </sequence>
        <sequence>
          <uuid value="0x0011" />
        </sequence>
      </sequence>
    </sequence>
  </attribute>
  <attribute id="0x0100">
    <text value="{name}" />
  </attribute>
  <attribute id="0x0101">
    <text value="Game Controller" />
  </attribute>
  <attribute id="0x0102">
    <text value="Sony Computer Entertainment" />
  </attribute>
  <attribute id="0x0201"><uint16 value="0x0111" /></attribute>
  <attribute id="0x0202"><uint8  value="0x08" /></attribute>
  <attribute id="0x0203"><uint8  value="0x00" /></attribute>
  <attribute id="0x0204"><boolean value="false" /></attribute>
  <attribute id="0x0205"><boolean value="true" /></attribute>
  <attribute id="0x0206">
    <sequence>
      <sequence>
        <uint8 value="0x22" />
        <text encoding="hex" value="{desc}" />
      </sequence>
    </sequence>
  </attribute>
  <attribute id="0x0207">
    <sequence>
      <sequence>
        <uint16 value="0x0409" />
        <uint16 value="0x0100" />
      </sequence>
    </sequence>
  </attribute>
  <attribute id="0x020b"><uint16 value="0x0100" /></attribute>
  <attribute id="0x020c"><uint16 value="0x0c80" /></attribute>
  <attribute id="0x020d"><boolean value="false" /></attribute>
  <attribute id="0x020e"><boolean value="true" /></attribute>
  <attribute id="0x020f"><uint16 value="0x0640" /></attribute>
  <attribute id="0x0210"><uint16 value="0x0640" /></attribute>
</record>
""".format(name=DEV_NAME, desc=desc_hex)


def feature_response(report_id: int):
    """Best-effort DATA response body (report_id + data) for a GET_REPORT."""
    n = FEATURE_LEN.get(report_id)
    if n is None:
        return None
    data = bytearray(n)
    if report_id == 0x02:
        # IMU calibration (36B): placeholder identity-ish values so host math
        # doesn't divide by zero. We don't expose motion sensing, so this only
        # needs to satisfy the driver's read, not be physically accurate.
        import struct
        vals = [0, 0, 0, 0, 0, 0,           # gyro bias
                0x0200, 0x0200, 0x0200,      # gyro speed plus
                0, 0, 0,                     # gyro speed minus
                0x4000, -0x4000, 0x4000,     # accel plus
                -0x4000, 0x4000, -0x4000]    # accel minus
        packed = b"".join(struct.pack("<h", v) for v in vals)
        data[: len(packed)] = packed[:n]
    return bytes([report_id]) + bytes(data)


# ---------------------------------------------------------------------------
# Report state / encoding
# ---------------------------------------------------------------------------
class ReportState:
    """Current axis/button values; encodes the DS4 Bluetooth 0x11 input report.

    Only the 8 inputs ds4bridge exposes (4 axes, 4 face buttons) are tracked.
    Everything else (D-pad, shoulder/trigger buttons, PS/touchpad, motion,
    touch) is held at a fixed neutral value in the encoded report.
    """

    __slots__ = ("lx", "ly", "rx", "ry", "buttons", "_counter")

    def __init__(self):
        self.lx = self.ly = self.rx = self.ry = 128   # 128 = center
        self.buttons = 0                                # bitmask of BUTTON_BITS
        self._counter = 0

    def payload9(self) -> bytes:
        b0 = DPAD_NEUTRAL | (self.buttons & 0xF0)
        return bytes([self.lx, self.ly, self.rx, self.ry, b0, 0x00,
                      (self._counter << 2) & 0xFC, 0x00, 0x00])

    def encode(self) -> bytes:
        """Full DS4 Bluetooth input report (0x11), 79 bytes, CRC-32 appended."""
        self._counter = (self._counter + 1) & 0x3F
        pre = bytes([0x11, 0xC0, 0x00]) + self.payload9()   # 12 bytes
        pre = pre + bytes(74 - len(pre))                     # pad to 74 bytes
        buf = bytes([0xA1]) + pre                            # HID transport header
        crc = zlib.crc32(buf) & 0xFFFFFFFF
        return buf + crc.to_bytes(4, "little")                # 79 bytes total
