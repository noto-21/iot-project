"""continuous four-sensor mqtt demo with one accelerating basement fault.

this simulates sensor behaviour, never predictions. normal rooms have small bounded
variation; only the basement develops the injected warm bias.
"""

import math
import time
from datetime import datetime, timezone
from uuid import uuid4


def demo_values(elapsed):
    phase = elapsed % 120
    if phase < 6:
        bias = 0.0
    elif phase < 26:
        bias = 7.0 * (phase - 6) / 20
    elif phase < 50:
        bias = 7.0
    elif phase < 70:
        bias = 7.0 * (70 - phase) / 20
    else:
        bias = 0.0
    return {
        f"temp-sensor-{sensor:03}": round(
            22
            + sensor * 0.1
            + 0.04 * math.sin(elapsed * 0.07 + sensor)
            + 0.035 * math.sin(elapsed * 0.83 + sensor * 2)
            + (bias if sensor == 4 else 0),
            2,
        )
        for sensor in range(1, 5)
    }


def publish_demo(publish, limit=None):
    """start once; publish every two seconds and repeat a 120-second fault cycle."""
    batch = "fake-basement-cycle-" + uuid4().hex[:8]
    start = time.monotonic()
    tick = sent = 0
    while True:
        time.sleep(max(0, start + tick * 2 - time.monotonic()))
        elapsed = time.monotonic() - start
        stamp = datetime.now(timezone.utc).isoformat()
        for device, value in demo_values(elapsed).items():
            publish(
                f"iot/sensors/{device}/temperature",
                dict(
                    device_id=device,
                    timestamp=stamp,
                    metrics=dict(temperature=value, units="C"),
                    status="active",
                    source="fake",
                    seed_batch=batch,
                    demo_elapsed_seconds=round(elapsed, 2),
                    demo_scenario="basement warm bias" if device.endswith("004") else "normal room",
                ),
            )
            sent += 1
            if limit and sent >= limit:
                return
        print(
            f"demo {elapsed:.1f}s: basement {demo_values(elapsed)['temp-sensor-004']:.2f} c; other rooms near 22 c",
            flush=True,
        )
        tick += 1
        # avoid catch-up bursts after sleep or a slow broker.
        if time.monotonic() > start + tick * 2 + 2:
            start = time.monotonic() - elapsed
            tick = int(elapsed / 2) + 1
