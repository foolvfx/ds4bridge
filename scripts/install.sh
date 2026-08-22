#!/usr/bin/env bash
# Installs ds4bridge as a systemd service on Raspberry Pi OS.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "run with sudo: sudo scripts/install.sh" >&2
  exit 1
fi

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_DIR=/opt/ds4bridge

apt-get update
apt-get install -y python3-dbus python3-gi

mkdir -p "$INSTALL_DIR"
rm -rf "$INSTALL_DIR/ds4bridge"
cp -r "$SRC_DIR/ds4bridge" "$INSTALL_DIR/ds4bridge"
cp "$SRC_DIR/systemd/ds4bridge.service" /etc/systemd/system/ds4bridge.service

# The DS4 Device ID (VID/PID) is what makes iOS recognize this as a real
# DualShock 4 instead of a generic HID device. It must be set manually
# because editing main.conf automatically is too easy to get wrong (it must
# go under [General], not its own [DeviceID] section).
if ! grep -q "^DeviceID = usb:054c:05c4:0100" /etc/bluetooth/main.conf 2>/dev/null; then
  cat <<'EOF'

ACTION NEEDED before the service will work:
  1. sudo nano /etc/bluetooth/main.conf
  2. Under the existing [General] section, add:
       DeviceID = usb:054c:05c4:0100
  3. sudo systemctl restart bluetooth

(This step only needs to be done once per Pi.)
EOF
fi

systemctl daemon-reload
systemctl enable --now ds4bridge.service

echo
echo "ds4bridge installed and started."
echo "  status: systemctl status ds4bridge"
echo "  logs:   journalctl -u ds4bridge -f"
