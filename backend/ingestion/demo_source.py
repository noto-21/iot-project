"""continuous mqtt demo with random room-specific kitchen, bedroom and basement trends.

this simulates sensor behaviour, never predictions. normal rooms have small bounded
variation; the living room never receives an injected fault.
"""

# file flow:
# build seeded room paths -> add normal sensor noise -> attach audit labels -> publish every
# two seconds.

import math
import time
from datetime import datetime, timezone
from functools import lru_cache
from uuid import uuid4

DEMO_CYCLE_SECONDS = 360


def _random_ramp(rng, peak):
    """a rising trend with plateaus and small reversals, bounded to 0.6 c steps."""
    path = [0.0]
    for index in range(45):
        gap = peak - path[-1]
        if gap <= 0.0001:
            break
        remaining = 45 - index
        step = (
            0.6
            if gap >= 0.6 * (remaining - 1) - 0.4
            else rng.choices([-0.4, -0.2, 0.0, 0.2, 0.4, 0.6], weights=[1, 1, 2, 4, 4, 2])[0]
        )
        path.append(round(min(peak, max(0.0, path[-1] + step)), 4))
    return path


def demo_plan(elapsed, seed=20261204):
    """random trends for named rooms; the living room is never assigned a fault."""
    return _cycle_plan(int(elapsed // DEMO_CYCLE_SECONDS), seed)


@lru_cache(maxsize=64)
def _cycle_plan(cycle, seed):
    import random

    rng = random.Random(seed + cycle * 19837)
    trends = {}

    # target offsets are relative to normal room values: bedroom 22, kitchen 22.3,
    # basement 22.4. the living room is deliberately absent from these fault plans.
    profiles = {
        "temp-sensor-002": ([6.0, 0.0], "bedroom 28 to 22"),
        "temp-sensor-003": ([2.7, -3.3, 0.0], "kitchen 25 to 19 to normal"),
        "temp-sensor-004": ([-7.4, 0.0], "basement 15 to normal"),
    }
    for device, (targets, description) in profiles.items():
        offsets = [0.0]

        # connect target points with random steps, then pause at each extreme.
        for target in targets:
            previous = offsets[-1]
            direction = 1 if target > previous else -1
            segment = _random_ramp(rng, abs(target - previous))
            offsets.extend(round(previous + direction * value, 4) for value in segment[1:])
            if target != 0:
                offsets.extend([target] * rng.randint(3, 7))
        trends[device] = dict(
            start=rng.randrange(6, 16, 2),
            offsets=tuple(offsets),
            step_seconds=2,
            direction=description,
        )
    return dict(trends=trends)


def normal_values(elapsed, seed=20261204):
    """small normal measurement noise; this is never an anomaly prediction."""
    import random

    rng = random.Random(seed + int(elapsed // 2) * 9779)
    return {
        f"temp-sensor-{n:03}": 22
        + (0.0 if n == 2 else n * 0.1)
        + 0.02 * math.sin(elapsed * 0.02 + n)
        + max(-0.05, min(0.05, rng.gauss(0, 0.025)))
        for n in range(1, 5)
    }


def demo_values(elapsed, seed=20261204):
    phase = elapsed % DEMO_CYCLE_SECONDS

    # add fault offsets to the independently generated normal measurement noise.
    values = normal_values(elapsed, seed)
    for device, trend in demo_plan(elapsed, seed)["trends"].items():
        position = (phase - trend["start"]) / trend["step_seconds"]
        offsets = trend["offsets"]
        # interpolate between planned steps when network timing lands between ticks.
        if 0 <= position < len(offsets) - 1:
            index = int(position)
            fraction = position - index
            values[device] += offsets[index] + fraction * (offsets[index + 1] - offsets[index])
    return {device: round(value, 2) for device, value in values.items()}


def publish_demo(publish, limit=None, seed=20261204, excluded_devices=()):
    """start once; publish every two seconds and repeat six-minute room-specific fault cycles."""
    batch = "fake-random-trends-" + uuid4().hex[:8]
    start = time.monotonic()
    tick = sent = 0
    while True:
        time.sleep(max(0, start + tick * 2 - time.monotonic()))
        elapsed = time.monotonic() - start
        stamp = datetime.now(timezone.utc).isoformat()
        excluded = excluded_devices() if callable(excluded_devices) else excluded_devices

        # publish actual simulated measurements; subscriber/ml decide their status.
        for device, value in demo_values(elapsed, seed).items():
            # a physical publisher owns these ids; never mix in simulated readings.
            if device in excluded:
                continue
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
                    simulation_seed=seed,
                    # synthetic ground truth is audit metadata, never an inference input.
                    expected_anomaly=abs(value - normal_values(elapsed, seed)[device]) >= 2.0,
                    reference_temperature_c=round(normal_values(elapsed, seed)[device], 4),
                    demo_scenario=(
                        demo_plan(elapsed, seed)["trends"][device]["direction"]
                        if device in demo_plan(elapsed, seed)["trends"]
                        else "normal room"
                    ),
                ),
            )
            sent += 1
            if limit and sent >= limit:
                return
        # one clearly labeled output row per sensor in the shared terminal.
        values = demo_values(elapsed, seed)
        for device, room in (
            ("temp-sensor-001", "living room"),
            ("temp-sensor-002", "bedroom"),
            ("temp-sensor-003", "kitchen"),
            ("temp-sensor-004", "basement"),
        ):
            if device in excluded:
                continue
            print(f"[{room}] {device}: {values[device]:.2f} c", flush=True)
        tick += 1
        # avoid catch-up bursts after sleep or a slow broker.
        if time.monotonic() > start + tick * 2 + 2:
            start = time.monotonic() - elapsed
            tick = int(elapsed / 2) + 1
