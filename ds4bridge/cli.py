"""
Manual test tool for a running ds4bridge daemon.

    python3 -m ds4bridge.cli

Then type commands, one per line:
    axis ls_x 1.0        set left-stick X to full right, holds until changed
    tap cross             press+release
    hold circle 1.5       press, wait 1.5s, release
    pulse ls_x 1.0 0.25   snap to value, hold, return to center
    center                center all axes, release all buttons
    quit
"""
import sys

from .client import DS4Bridge, DS4BridgeError

HELP = """commands:
  axis <ls_x|ls_y|rs_x|rs_y> <-1..1>
  tap <cross|circle|triangle|square>
  hold <button> <seconds>
  pulse <axis> <value> <seconds>
  center
  quit"""


def main():
    try:
        bridge = DS4Bridge().connect()
    except DS4BridgeError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)

    with bridge:
        print("connected to ds4bridge daemon.\n" + HELP)
        for line in sys.stdin:
            parts = line.split()
            if not parts:
                continue
            cmd, args = parts[0], parts[1:]
            try:
                if cmd == "axis":
                    bridge.set_axis(args[0], float(args[1]))
                elif cmd == "tap":
                    bridge.tap(args[0])
                elif cmd == "hold":
                    bridge.hold(args[0], float(args[1]))
                elif cmd == "pulse":
                    bridge.pulse_axis(args[0], float(args[1]), float(args[2]))
                elif cmd == "center":
                    bridge.center_all()
                elif cmd in ("quit", "q"):
                    break
                else:
                    print(HELP)
            except (IndexError, ValueError) as e:
                print(f"bad command: {e}\n{HELP}")
            except DS4BridgeError as e:
                print(f"error: {e}")


if __name__ == "__main__":
    main()
