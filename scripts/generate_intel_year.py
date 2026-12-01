"""generate a clearly synthetic year from four intel sensor profiles and cadences.

run: python -B -m scripts.generate_intel_year
no source file, previous test fixture, trained model, mqtt service or database changes.
"""

# file flow:
# build the older intel-inspired synthetic-year experiment; this is separate from the
# current live generator.

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "backend/ml/datasets/raw/release_v3/datasets/intel/not-interpolated/clean"
OUTPUT = ROOT / "backend/ml/datasets/processed/intel_four_sensor_365d.csv"
METADATA = OUTPUT.with_name("intel_four_sensor_365d_metadata.json")
DAYS = 365
SECONDS = DAYS * 86400
SEED = 20261130
START = pd.Timestamp("2025-01-01T00:00:00Z")
SENSORS = [
    (1, "temp-sensor-001"),
    (4, "temp-sensor-002"),
    (6, "temp-sensor-003"),
    (19, "temp-sensor-004"),
]
FAULTS = ["spike", "noise", "bias", "drift", "polynomial_drift", "stuck"]


def split_at(offsets):
    """a common calendar split for all four sensors; embargo feature windows later."""
    return np.where(
        offsets < SECONDS * 0.70, "train", np.where(offsets < SECONDS * 0.85, "validation", "test")
    )


def generate(realistic=False, seed=SEED, random_faults=False):
    if realistic:
        output = OUTPUT.with_name(f"realistic_rooms_365d_seed{seed}.csv")
    elif seed != SEED or random_faults:
        suffix = "_random" if random_faults else ""
        output = OUTPUT.with_name(f"intel_four_sensor_365d_seed{seed}{suffix}.csv")
    else:
        output = OUTPUT
    metadata_path = output.with_name(output.stem + "_metadata.json")
    if output.exists() or metadata_path.exists():
        raise RuntimeError("synthetic year already exists; refusing to overwrite a fixed dataset")
    output.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    # a shared synthetic weather component preserves some inter-room correlation.
    weather = np.zeros(DAYS + 1)
    for day in range(1, DAYS + 1):
        weather[day] = 0.9 * weather[day - 1] + rng.normal(0, 0.12)
    series, profiles, event_plan = [], [], []
    for mote, device in SENSORS:
        source = SOURCE / f"Node{mote:02}_clean.txt"
        raw = pd.read_csv(source, usecols=["timestamp", "temperature"])
        timestamps = pd.to_datetime(raw.timestamp.str.strip("'"), utc=True, errors="coerce")
        values = pd.to_numeric(raw.temperature, errors="coerce")
        clean = pd.DataFrame({"temperature": values.to_numpy()}, index=timestamps)
        clean = clean.loc[clean.index.notna() & np.isfinite(clean.temperature)].sort_index()
        clean = clean.loc[~clean.index.duplicated()]
        intervals = clean.index.to_series().diff().dt.total_seconds().dropna().to_numpy()
        intervals = intervals[intervals > 0]
        # sample positive observed gaps, including real irregularity and outages.
        batches = []
        elapsed = float(rng.uniform(0, 60))
        while elapsed < SECONDS:
            batch = elapsed + np.cumsum(rng.choice(intervals, size=100000, replace=True))
            batches.append(batch[batch < SECONDS])
            elapsed = float(batch[-1])
        offsets = np.concatenate(batches)
        minute = clean.index.hour * 60 + clean.index.minute
        daily_profile = clean.groupby(minute).temperature.median().reindex(range(1440))
        daily_profile = (
            daily_profile.interpolate(limit_direction="both")
            .rolling(31, center=True, min_periods=1)
            .mean()
            .to_numpy()
        )
        # periodic interpolation avoids restarting a copied day at each midnight.
        minute_of_day = offsets % 86400 / 60
        pattern = np.interp(
            minute_of_day, np.r_[np.arange(1440), 1440], np.r_[daily_profile, daily_profile[0]]
        )
        differences = clean.temperature.diff().dropna().to_numpy()
        noise_scale = float(
            np.clip(np.median(np.abs(differences - np.median(differences))) / 0.6745, 0.01, 0.06)
        )
        # annual variation is an explicit assumption; one week cannot establish seasons.
        annual = 1.5 * np.sin(2 * np.pi * (offsets / 86400 - 100) / 365)
        weather_at = np.interp(offsets / 86400, np.arange(DAYS + 1), weather)
        temperature = pattern + annual + weather_at + rng.normal(0, noise_scale, size=len(offsets))
        if realistic:
            # comfortable room assumptions, not actual measurements from a house.
            baseline = dict(zip([device for _, device in SENSORS], [21.5, 20.5, 22.0, 19.5]))[
                device
            ]
            hour = offsets % 86400 / 3600
            daily = 0.30 * np.sin(2 * np.pi * (hour - 8) / 24)
            hvac = 0.04 * np.sin(2 * np.pi * offsets / 600 + mote)
            annual = 0.25 * np.sin(2 * np.pi * (offsets / 86400 - 100) / 365)
            noise_scale = 0.015
            measurement_noise = np.clip(rng.normal(0, noise_scale, len(offsets)), -0.045, 0.045)
            temperature = baseline + daily + hvac + annual + 0.25 * weather_at + measurement_noise
            if device == "temp-sensor-003":
                # ordinary cooking is a smooth, normal room pattern, not a sensor fault.
                temperature += 0.35 * np.exp(-0.5 * ((hour - 18) / 0.8) ** 2)
        labels = np.zeros(len(offsets), dtype=np.int8)
        fault_codes = np.zeros(len(offsets), dtype=np.int8)
        event_ids = np.zeros(len(offsets), dtype=np.int32)
        for day in range(DAYS):
            if (realistic or random_faults) and rng.random() >= 0.45:
                continue
            kind = (
                str(rng.choice(FAULTS))
                if (realistic or random_faults)
                else FAULTS[(day + SENSORS.index((mote, device))) % len(FAULTS)]
            )
            # one separate event per sensor/day, well away from the day boundaries.
            begin = day * 86400 + float(rng.uniform(3600, 72000))
            minutes = {
                "spike": (2, 5),
                "noise": (5, 15),
                "bias": (20, 45),
                "drift": (30, 90),
                "polynomial_drift": (30, 90),
                "stuck": (30, 60),
            }[kind]
            duration = float(rng.uniform(*minutes) * 60)
            if realistic or random_faults:
                # events may happen at night too; their timing/type do not follow a fixed cycle.
                begin = day * 86400 + float(rng.uniform(0, 86400 - duration))
            lo, hi = np.searchsorted(offsets, [begin, begin + duration])
            event_id = mote * 1000 + day + 1
            event_plan.append(
                {
                    "device_id": device,
                    "lab_mote_id": mote,
                    "event_id": event_id,
                    "fault_type": kind,
                    "start_offset_seconds": begin,
                    "duration_seconds": duration,
                    "observed_rows": int(hi - lo),
                }
            )
            if hi == lo:
                continue
            fraction = (offsets[lo:hi] - begin) / duration
            direction = float(rng.choice([-1, 1]))
            if realistic:
                # adjust offset magnitude within the envelope instead of clipping temperatures flat.
                margin = (
                    25.5 - float(temperature[lo:hi].max())
                    if direction > 0
                    else float(temperature[lo:hi].min()) - 18
                )
                if margin < 0.25:
                    direction *= -1
                    margin = (
                        25.5 - float(temperature[lo:hi].max())
                        if direction > 0
                        else float(temperature[lo:hi].min()) - 18
                    )
                amplitude = min(float(rng.uniform(0.3, 0.8)), 0.8 * max(0, margin))
                if kind == "noise":
                    temperature[lo:hi] += np.clip(rng.normal(0, 0.07, hi - lo), -0.18, 0.18)
                elif kind == "drift":
                    temperature[lo:hi] += direction * amplitude * fraction
                elif kind == "polynomial_drift":
                    temperature[lo:hi] += direction * amplitude * fraction**2
                elif kind == "stuck":
                    temperature[lo:hi] = temperature[max(0, lo - 1)]
                else:
                    temperature[lo:hi] += direction * amplitude
            elif kind == "spike":
                temperature[lo:hi] += direction * rng.uniform(7, 10)
            elif kind == "noise":
                temperature[lo:hi] += rng.normal(0, 2, size=hi - lo)
            elif kind == "bias":
                temperature[lo:hi] += direction * rng.uniform(3, 5)
            elif kind == "drift":
                temperature[lo:hi] += direction * 5 * fraction
            elif kind == "polynomial_drift":
                temperature[lo:hi] += direction * 6 * fraction**2
            else:
                temperature[lo:hi] = temperature[max(0, lo - 1)]
            labels[lo:hi] = 1
            fault_codes[lo:hi] = FAULTS.index(kind) + 1
            event_ids[lo:hi] = event_id
        temperature = np.round(temperature, 2 if realistic else 3)
        if realistic:
            assert np.all((temperature >= 18) & (temperature <= 25.5)), "room envelope exceeded"
        assert np.isfinite(temperature).all() and np.all(np.diff(offsets) > 0)
        profiles.append(
            {
                "lab_mote_id": mote,
                "device_id": device,
                "source": source.name,
                "source_rows": len(clean),
                "source_start": str(clean.index.min()),
                "source_end": str(clean.index.max()),
                "source_interval_quantiles_seconds": {
                    str(q): float(np.quantile(intervals, q)) for q in [0.1, 0.5, 0.9]
                },
                "generated_rows": len(offsets),
                "generated_interval_quantiles_seconds": {
                    str(q): float(np.quantile(np.diff(offsets), q)) for q in [0.1, 0.5, 0.9]
                },
                "measurement_noise_std_c": noise_scale,
                "generated_temperature_min_c": float(temperature.min()),
                "generated_temperature_max_c": float(temperature.max()),
                "assumed_room_baseline_c": baseline if realistic else None,
            }
        )
        series.append((mote, device, offsets, temperature, labels, fault_codes, event_ids))
        print("generated sensor:", mote, device, "rows:", len(offsets), flush=True)
    totals = []
    count = 0
    previous = None
    # write one chronologically sorted file in daily chunks, rather than keeping millions of strings in memory.
    with output.open("x", encoding="utf-8", newline="") as handle:
        for day in range(DAYS):
            parts = []
            for mote, device, offsets, temp, labels, codes, events in series:
                lo, hi = np.searchsorted(offsets, [day * 86400, (day + 1) * 86400])
                current = offsets[lo:hi]
                parts.append(
                    pd.DataFrame(
                        {
                            "timestamp": START + pd.to_timedelta(current, unit="s"),
                            "device_id": device,
                            "lab_mote_id": mote,
                            "temperature_c": temp[lo:hi],
                            "units": "C",
                            "reported_status": "active",
                            "is_synthetic": True,
                            "expected_anomaly": labels[lo:hi],
                            "fault_type": np.array(["normal"] + FAULTS)[codes[lo:hi]],
                            "event_id": events[lo:hi],
                            "split": split_at(current),
                        }
                    )
                )
            chunk = pd.concat(parts, ignore_index=True).sort_values(["timestamp", "device_id"])
            assert len(chunk) > 0 and chunk.timestamp.is_monotonic_increasing
            if previous is not None:
                assert chunk.timestamp.iloc[0] >= previous
            previous = chunk.timestamp.iloc[-1]
            chunk.to_csv(
                handle, index=False, header=(day == 0), date_format="%Y-%m-%dT%H:%M:%S.%f%z"
            )
            count += len(chunk)
            totals.append(
                chunk.groupby(["split", "device_id", "fault_type"])
                .size()
                .rename("rows")
                .reset_index()
            )
            if (day + 1) % 60 == 0:
                print("written days:", day + 1, flush=True)
    counts = (
        pd.concat(totals).groupby(["split", "device_id", "fault_type"], as_index=False).rows.sum()
    )
    assert counts.groupby("split").fault_type.nunique().eq(7).all()
    metadata = {
        "dataset": "realistic_rooms_synthetic_year_v1"
        if realistic
        else "synthetic_intel_four_sensor_year_v1",
        "is_synthetic": True,
        "seed": seed,
        "profile": "comfortable_rooms" if realistic else "intel_profiles",
        "assumed_temperature_envelope_c": [18, 25.5] if realistic else None,
        "measurement_resolution_c": 0.01 if realistic else 0.001,
        "fault_probability_per_sensor_day": 0.45 if (realistic or random_faults) else 1.0,
        "fault_family_selection": "random" if (realistic or random_faults) else "cyclic",
        "calendar_days": DAYS,
        "start_utc": str(START),
        "end_exclusive_utc": str(START + pd.Timedelta(days=DAYS)),
        "rows": count,
        "sensor_count": 4,
        "profiles": profiles,
        "counts": counts.to_dict(orient="records"),
        "event_plan": event_plan,
        "planned_events": len(event_plan),
        "events_without_observations": sum(e["observed_rows"] == 0 for e in event_plan),
        "temperature_generation": "assumed comfortable room baselines + smooth daily/hvac/annual cycles + shared weather + bounded measurement noise; kitchen cooking is normal"
        if realistic
        else "empirical median time-of-day profile + assumed annual sinusoid + shared daily weather + measurement noise",
        "frequency_generation": "independent renewal sampling from each selected sensor positive interarrival distribution, including observed long gaps",
        "split_policy": "common elapsed-calendar-time 70/15/15; apply a 5-minute boundary embargo during feature/model preparation",
        "ground_truth_columns_never_predictors": [
            "expected_anomaly",
            "fault_type",
            "event_id",
            "split",
            "is_synthetic",
        ],
        "limitations": [
            "365 synthetic days, not 365 collected days",
            "seasonality/weather/room envelopes are simulation assumptions, not observed household behavior",
            "generated patterns share source profiles; this does not establish real-home generalization",
            "device_id mapping to four lab profiles is a simulation convention, not physical room identity",
            "fault labels denote injection-active time; first moments may be indistinguishable from normal",
            "original intel benchmark and inspected third_test.csv remain unchanged",
        ],
        "source_attribution": "Benchmark datasets release v3; Bas de Bruijn, Tuan Anh Nguyen, Doina Bucur, Kenji Tei; CC BY-SA 4.0",
    }
    metadata_path.write_text(json.dumps(metadata, indent=2, allow_nan=False), encoding="utf-8")
    print("saved:", output, "rows:", count, "bytes:", output.stat().st_size)
    print(counts.groupby(["split", "fault_type"]).rows.sum().to_string())
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--realistic", action="store_true", help="comfortable rooms with subtle random faults"
    )
    parser.add_argument(
        "--seed", type=int, help="a different seed creates a new realistic file without overwriting"
    )
    parser.add_argument(
        "--random-faults",
        action="store_true",
        help="randomize fault occurrence and type while retaining model-style sizes",
    )
    args = parser.parse_args()
    chosen_seed = args.seed if args.seed is not None else SEED + 1 if args.realistic else SEED
    generate(realistic=args.realistic, seed=chosen_seed, random_faults=args.random_faults)
