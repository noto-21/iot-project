"""transactional live state for the same causal baseline used during training.

state advances only after a database commit. the small local checkpoint preserves
accepted normal readings across subscriber restarts; it contains no credentials.
"""

# file flow:
# restore committed baselines -> prepare a temporary next state -> compare fresh peers ->
# checkpoint after database success.

import json
import logging
import os
from copy import deepcopy
from datetime import datetime
from itertools import groupby
from pathlib import Path

import numpy as np

from backend.ml.room_cycles import NormalBaseline


class LiveBaselineState:
    def __init__(self, version, path=None):
        self.version = version
        self.path = Path(path) if path else None
        self.devices = {}

        # restore only a checkpoint belonging to this model version.
        if self.path and self.path.exists():
            try:
                data = json.loads(self.path.read_text())
                if data["version"] == version:
                    for device, state in data["devices"].items():
                        state["tracker"] = NormalBaseline(**state["tracker"])
                        self.devices[device] = state
                    logging.info(
                        "restored isolation baseline state for %s devices", len(self.devices)
                    )
            except (OSError, ValueError, KeyError, TypeError):
                # corrupted state cannot silently become a trusted baseline.
                raise RuntimeError(
                    "invalid baseline checkpoint; inspect it before restarting"
                ) from None

    def prepare(self, readings):
        """calculate a proposed state and per-reading inputs without mutating committed state."""

        # step 1: work on a copy so a failed database write cannot advance the model.
        working = deepcopy(self.devices)

        # step 2: one device/timestamp contributes once, even if mqtt redelivers it.
        unique = {}
        for row in readings:
            unique.setdefault((row["device_id"], row["timestamp"]), row)

        # step 3: process earlier measurements first; group simultaneous room readings.
        ordered = sorted(unique.values(), key=lambda r: (r["timestamp"], r["device_id"]))
        prepared = {}

        for stamp, group in groupby(ordered, key=lambda r: r["timestamp"]):
            rows = list(group)
            at = datetime.fromisoformat(stamp)
            advanced = []
            # first update every sensor at this measurement time, then compare peers.
            for row in rows:
                device = row["device_id"]
                previous = working.get(device)

                # a duplicate can reuse its input; an older arrival cannot use future state.
                if previous and stamp <= previous["stamp"]:
                    prepared[(device, stamp)] = (
                        previous["features"]
                        if stamp == previous["stamp"]
                        else dict(baseline_ready=False, seconds_since_previous=None)
                    )
                    continue

                # inactive sensors do not supply a normal baseline or a fresh peer value.
                if row["reported_status"] != "active":
                    if previous:
                        previous["active"] = False
                    prepared[(device, stamp)] = dict(
                        baseline_ready=False,
                        seconds_since_previous=None,
                    )
                    continue

                elapsed = (
                    (at - datetime.fromisoformat(previous["stamp"])).total_seconds()
                    if previous
                    else None
                )
                # after a long reporting gap, reacquire a baseline instead of treating
                # an unobserved room-temperature change as a confirmed fault.
                if elapsed is not None and elapsed > 300:
                    previous = None
                    elapsed = None

                # step 4: obtain the baseline before accepting this new measurement.
                tracker = previous["tracker"] if previous else NormalBaseline()
                value = float(np.float32(row["temperature_c"]))
                baseline = float(np.float32(tracker.step(value)))
                working[device] = dict(
                    tracker=tracker,
                    stamp=stamp,
                    value=value,
                    baseline=baseline,
                    deviation=float(np.float32(value - baseline)),
                    active=True,
                    count=(previous["count"] + 1 if previous else 1),
                    elapsed=elapsed,
                )
                advanced.append(device)

            # step 5: compare each updated room with fresh peers at this same time.
            for device in advanced:
                state = working[device]
                peers = [
                    other
                    for key, other in working.items()
                    if key != device
                    and other["active"]
                    and 0 <= (at - datetime.fromisoformat(other["stamp"])).total_seconds() <= 30
                ]
                peer_deviation = (
                    float(np.median([p["deviation"] for p in peers])) if peers else None
                )
                peer_mean = float(np.mean([p["value"] for p in peers])) if peers else None

                # these two numerical model features match the training feature order.
                # the remaining fields explain readiness and the final alert decision.
                features = dict(
                    relative_deviation=float(np.float32(state["deviation"] / 2)),
                    peer_residual_c=float(np.float32(state["deviation"] - peer_deviation))
                    if peers
                    else None,
                    baseline_c=state["baseline"],
                    deviation_from_baseline_c=state["deviation"],
                    baseline_frozen=state["tracker"].frozen,
                    baseline_ready=state["count"] >= 5 and len(peers) >= 2,
                    baseline_observation_count=state["count"],
                    seconds_since_previous=state["elapsed"],
                    other_rooms_average_c=peer_mean,
                    other_rooms_count=len(peers),
                    sensor_active=True,
                )
                state["features"] = features
                prepared[(device, stamp)] = features

        # the subscriber commits this proposed state only after postgres succeeds.
        return working, prepared

    def commit(self, proposed):
        """accept database-committed state and save a checkpoint atomically."""
        self.devices = proposed
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            devices = {
                key: dict(value, tracker=value["tracker"].serialize())
                for key, value in self.devices.items()
            }

            # replace the checkpoint only after a complete, flushed json write.
            pending = self.path.with_suffix(".tmp")
            try:
                with pending.open("w") as handle:
                    json.dump(dict(version=self.version, devices=devices), handle, allow_nan=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(pending, self.path)
            except OSError:
                logging.error(
                    "database committed, but baseline checkpoint could not be saved; inspect local disk access"
                )
