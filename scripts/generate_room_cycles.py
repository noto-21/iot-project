"""generate one compressed year of fully synthetic, labelled two-second readings.

run: python -B -m scripts.generate_room_cycles
this does not overwrite prior datasets or change mqtt, database, or deployed models.
"""

# file flow:
# generate each independent synthetic day -> write compressed arrays -> save label counts
# and event metadata.

import argparse
import json
import os
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np

from backend.ml.room_cycles import (
    DAYS,
    DEVICES,
    INTERVAL_SECONDS,
    POINTS_PER_DAY,
    SEED,
    generate_day,
)

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    output = ROOT / f"backend/ml/datasets/processed/room_cycles_365d_seed{args.seed}.npz"
    metadata_path = output.with_suffix(".json")
    if output.exists() or metadata_path.exists():
        raise RuntimeError("dataset already exists; choose a different seed to preserve it")
    output.parent.mkdir(parents=True, exist_ok=True)
    pending = output.with_suffix(".partial")
    if pending.exists():
        raise RuntimeError("an incomplete generation exists; inspect it before restarting")
    events = []
    positives = 0
    min_value = float("inf")
    max_value = float("-inf")
    daily = []
    with ZipFile(
        pending, "w", compression=ZIP_DEFLATED, compresslevel=3, allowZip64=True
    ) as archive:
        for day in range(DAYS):
            arrays, plan = generate_day(day, args.seed)
            for key, value in arrays.items():
                with archive.open(f"day_{day:03}_{key}.npy", "w", force_zip64=True) as member:
                    np.lib.format.write_array(member, value, allow_pickle=False)
            events.extend(plan)
            count = int(arrays["expected_anomaly"].sum())
            positives += count
            daily.append(
                dict(day=day, readings=POINTS_PER_DAY * 4, anomaly_readings=count, events=len(plan))
            )
            min_value = min(min_value, float(arrays["temperature_c"].min()))
            max_value = max(max_value, float(arrays["temperature_c"].max()))
            if day % 20 == 0 or day == DAYS - 1:
                print(
                    f"generated {day + 1}/365 days; {(day + 1) * POINTS_PER_DAY * 4:,} readings",
                    flush=True,
                )
    os.replace(pending, output)
    metadata = dict(
        status="complete",
        is_synthetic=True,
        seed=args.seed,
        calendar_days=DAYS,
        start="2025-01-01T00:00:00Z",
        end_exclusive="2026-01-01T00:00:00Z",
        interval_seconds=INTERVAL_SECONDS,
        devices=DEVICES,
        readings=DAYS * POINTS_PER_DAY * 4,
        anomaly_readings=positives,
        normal_readings=DAYS * POINTS_PER_DAY * 4 - positives,
        temperature_range_c=[min_value, max_value],
        label_definition="expected_anomaly=1 when the injected offset from counterfactual normal is >=2 c; event_id marks the full fault including transitions",
        recovery="planned independently of the model",
        daily=daily,
        events=events,
    )
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n")
    print(
        json.dumps({k: v for k, v in metadata.items() if k not in {"events", "daily"}}, indent=2),
        flush=True,
    )
    print("compressed dataset:", output, flush=True)


if __name__ == "__main__":
    main()
