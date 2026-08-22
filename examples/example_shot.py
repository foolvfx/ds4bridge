"""
Example: a simple programmed gimbal move using the ds4bridge client API.

Run this on the same Pi that's running the ds4bridge service, with an iPhone
already paired and the DJI Ronin app open on its Game Controller screen.
"""
from ds4bridge import DS4Bridge

with DS4Bridge() as pad:
    # Smooth pan right over 2s, then smooth pan back to center over 2s.
    pad.ramp_axis("ls_x", to_value=1.0, duration=2.0)
    pad.ramp_axis("ls_x", to_value=0.0, duration=2.0, from_value=1.0)

    # A quick, snappy yaw flick instead of a smooth ramp.
    pad.pulse_axis("ls_x", value=1.0, duration=0.25)

    # Tap a face button (e.g. mapped to shutter/record in the Ronin app).
    pad.tap("cross")
