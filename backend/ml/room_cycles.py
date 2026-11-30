"""labelled synthetic room cycles and causal baseline features for offline experiments.

labels and counterfactual normal temperatures are never model features. this module
is shared by the evaluated isolation forest and its live baseline state.
"""

# file flow:
# generate labelled research data; share the same frozen-normal baseline algorithm with live
# inference.

from bisect import bisect_left, insort
from collections import deque

import numpy as np
import pandas as pd

SEED = 20261203
DAYS = 365
INTERVAL_SECONDS = 2
POINTS_PER_DAY = 86400 // INTERVAL_SECONDS
DEVICES = [f"temp-sensor-{i:03}" for i in range(1, 5)]
FEATURES = ["relative_deviation", "peer_residual_c"]


def generate_day(day, seed=SEED):
    """independent day seeds allow reproducibility without sharing train/test events."""
    rng = np.random.default_rng(np.random.SeedSequence([seed, day]))
    seconds = np.arange(POINTS_PER_DAY) * INTERVAL_SECONDS
    absolute = day * 86400 + seconds
    season = 1.2 * np.sin(2 * np.pi * absolute / (365 * 86400))
    daily = 0.45 * np.sin(2 * np.pi * seconds / 86400 - 1.4)
    anchors = rng.normal(0, 0.12, (145, 4))
    weather = np.column_stack(
        [np.interp(seconds, np.linspace(0, 86400, 145), anchors[:, i]) for i in range(4)]
    )
    normal = (
        np.array([22.1, 22.2, 22.3, 22.4])
        + season[:, None]
        + daily[:, None]
        + weather
        + rng.normal(0, 0.035, (POINTS_PER_DAY, 4))
    ).astype("float32")
    # normal cooking/warming is modest and remains inside the two-degree fault tolerance.
    cooking = 0.7 * np.exp(-(((seconds - 18 * 3600) / 1800) ** 2))
    normal[:, 2] += cooking.astype("float32")
    measured = normal.copy()
    event_ids = np.zeros_like(measured, dtype="int32")
    labels = np.zeros_like(measured, dtype="uint8")
    events = []
    # one fault at a time, with different timing, room, peak and recovery duration.
    slots = rng.choice(np.arange(1200, 84000, 1200), size=int(rng.integers(5, 13)), replace=False)
    for ordinal, start in enumerate(sorted(slots), 1):
        start += int(rng.integers(0, 400))
        sensor = int(rng.integers(0, 4))
        rise = int(rng.choice([10, 20, 30, 60, 120]))
        hold = int(rng.integers(20, 181))
        fall = int(rng.integers(20, 121))
        peak = float(rng.uniform(3, 9))
        begin = start // 2
        offsets = np.arange(0, rise + hold + fall, 2)
        bias = np.interp(offsets, [0, rise, rise + hold, rise + hold + fall], [0, peak, peak, 0])
        stop = begin + len(bias)
        event_id = day * 100 + ordinal
        measured[begin:stop, sensor] += bias.astype("float32")
        event_ids[begin:stop, sensor] = event_id
        # two labels distinguish the entire injection from the operational anomaly.
        # the evaluation target is a known sensor offset of at least two degrees.
        labels[begin:stop, sensor] = (bias >= 2).astype("uint8")
        events.append(
            dict(
                event_id=event_id,
                day=day,
                device_id=DEVICES[sensor],
                start_second=int(start),
                rise_seconds=rise,
                hold_seconds=hold,
                recovery_seconds=fall,
                peak_offset_c=peak,
                fault_type="rapid_heat" if rise <= 30 else "gradual_heat",
            )
        )
    return dict(
        temperature_c=measured, normal_c=normal, expected_anomaly=labels, event_id=event_ids
    ), events


class NormalBaseline:
    """bounded, serializable version of the exact training baseline algorithm."""

    def __init__(self, samples=(), baseline=None, frozen=False, window=900):
        self.accepted = deque(float(v) for v in samples)
        self.ordered = sorted(self.accepted)
        self.baseline = baseline
        self.frozen = frozen
        self.window = window

    def step(self, value):
        value = float(value)
        if self.baseline is None:
            self.baseline = value
        if not self.frozen and self.ordered:
            n = len(self.ordered)
            self.baseline = (self.ordered[(n - 1) // 2] + self.ordered[n // 2]) / 2

        # expose the earlier baseline before the current value can update the window.
        before = self.baseline
        deviation = abs(value - before)

        # release only near the old baseline; a large excursion keeps it frozen.
        if self.frozen and deviation <= 0.5:
            self.frozen = False
        if deviation >= 2.0:
            self.frozen = True

        # accept normal values only, retaining a bounded sorted window for its median.
        if not self.frozen:
            self.accepted.append(value)
            insort(self.ordered, value)
            if len(self.accepted) > self.window:
                self.ordered.pop(bisect_left(self.ordered, self.accepted.popleft()))
        return before

    def serialize(self):
        return dict(
            samples=list(self.accepted),
            baseline=self.baseline,
            frozen=self.frozen,
            window=self.window,
        )


def adaptive_baseline(values, window=900, tolerance=2.0):
    """use earlier accepted samples and freeze through a >=2 c excursion."""
    if tolerance != 2.0:
        raise ValueError("training baseline tolerance is fixed at 2 c")
    tracker = NormalBaseline(window=window)
    return np.asarray([tracker.step(value) for value in values], dtype="float32")


def feature_day(arrays, day, warmup_seconds=1800):
    """prepare relative features from measurements; diagnostic labels stay separate."""
    values = arrays["temperature_c"]
    baseline = np.column_stack([adaptive_baseline(values[:, i]) for i in range(4)])
    deviation = values - baseline

    # compare baseline-relative changes, rather than confusing naturally warmer rooms
    # with sensor faults. the median limits the influence of one drifting peer.
    peer = np.column_stack([np.median(np.delete(deviation, i, axis=1), axis=1) for i in range(4)])
    features = np.stack([deviation / 2.0, deviation - peer], axis=2).astype("float32")
    mask = np.repeat(np.arange(len(values)) * 2 >= warmup_seconds, 4)
    # source order is timestamp first, then device; one row per reading.
    metadata = pd.DataFrame(
        dict(
            day=day,
            second=np.repeat(np.arange(len(values)) * 2, 4),
            device=np.tile(np.arange(4), len(values)),
            label=arrays["expected_anomaly"].reshape(-1),
            event_id=arrays["event_id"].reshape(-1),
            temperature_c=values.reshape(-1),
            baseline_c=baseline.reshape(-1),
            deviation_c=deviation.reshape(-1),
        )
    )
    return features.reshape(-1, len(FEATURES))[mask], metadata.loc[mask].reset_index(drop=True)
