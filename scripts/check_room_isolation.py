"""stress-check the frozen candidate on independent synthetic inputs, without tuning."""

# file flow:
# load the frozen candidate -> score new patterns and an independent week -> save results
# without refitting.

import json
from pathlib import Path

import joblib
import numpy as np

from backend.ingestion.demo_source import DEMO_CYCLE_SECONDS, demo_values, normal_values
from backend.ml.room_cycles import feature_day, generate_day
from scripts.train_room_isolation import metrics

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "backend/ml/reports/room_cycles_isolation"


def check_additional_week(bundle):
    """create and score seven new days; neither model nor threshold is refitted."""
    from zipfile import ZIP_DEFLATED, ZipFile

    output = ROOT / "backend/ml/datasets/processed/room_cycles_additional_7d_seed20261204.npz"
    sidecar = output.with_suffix(".json")
    if not output.exists():
        events = []
        with ZipFile(output, "x", compression=ZIP_DEFLATED, compresslevel=3) as archive:
            for index in range(7):
                arrays, plan = generate_day(365 + index, seed=20261204)
                events.extend(plan)
                for key, value in arrays.items():
                    with archive.open(f"day_{index:03}_{key}.npy", "w", force_zip64=True) as member:
                        np.lib.format.write_array(member, value, allow_pickle=False)
        sidecar.write_text(
            json.dumps(
                dict(
                    seed=20261204,
                    days=7,
                    readings=7 * 43200 * 4,
                    interval_seconds=2,
                    events=events,
                    independent_of_training=True,
                ),
                indent=2,
            )
        )
    scores = []
    labels = []
    gates = []
    with np.load(output, allow_pickle=False) as archive:
        for index in range(7):
            arrays = {
                key: archive[f"day_{index:03}_{key}"]
                for key in ("temperature_c", "normal_c", "expected_anomaly", "event_id")
            }
            x, meta = feature_day(arrays, index)
            scores.append(-bundle["pipeline"].score_samples(x))
            labels.append(meta.label.to_numpy())
            gates.append(meta.deviation_c.abs().to_numpy() >= 2)
    score = np.concatenate(scores)
    y = np.concatenate(labels)
    gate = np.concatenate(gates)
    raw = metrics(y, score, bundle["threshold"])
    qualified = metrics(y, ((score >= bundle["threshold"]) & gate).astype(float), 0.5)
    qualified.pop("roc_auc")
    qualified.pop("pr_auc_ap")
    result = dict(
        total_generated_readings=7 * 43200 * 4,
        evaluated_after_warmup=len(y),
        seed=20261204,
        raw_model=raw,
        model_plus_baseline=qualified,
    )
    (REPORT / "additional_week.json").write_text(json.dumps(result, indent=2) + "\n")
    print("additional_week", json.dumps(result), flush=True)


def main():
    bundle = joblib.load(ROOT / "backend/ml/experiments/room_cycles_isolation_forest.joblib")
    cases = {}
    arrays, _ = generate_day(20, seed=20261204)
    cases["independent_seed_heating"] = arrays
    rng = np.random.default_rng(20261204)
    normal = arrays["normal_c"] + 5
    cases["warm_house_without_faults"] = dict(
        temperature_c=normal,
        normal_c=normal,
        expected_anomaly=np.zeros_like(normal, dtype="uint8"),
        event_id=np.zeros_like(normal, dtype="int32"),
    )
    stable = (np.array([22.1, 22.2, 22.3, 22.4]) + rng.normal(0, 0.001, normal.shape)).astype(
        "float32"
    )
    cases["stable_sensors_without_faults"] = dict(
        temperature_c=stable,
        normal_c=stable,
        expected_anomaly=np.zeros_like(stable, dtype="uint8"),
        event_id=np.zeros_like(stable, dtype="int32"),
    )
    seconds = np.arange(0, 3600, 2)
    values = np.array([list(demo_values(t).values()) for t in seconds], dtype="float32")
    counterfactual = np.array([list(normal_values(t).values()) for t in seconds], dtype="float32")
    labels = (np.abs(values - counterfactual) >= 2).astype("uint8")
    events = np.zeros_like(values, dtype="int32")
    for sensor in range(4):
        faulting = np.abs(values[:, sensor] - counterfactual[:, sensor]) > 0.02
        events[faulting, sensor] = (seconds[faulting] // DEMO_CYCLE_SECONDS + 1) * 10 + sensor
    cases["actual_publisher_pattern"] = dict(
        temperature_c=values, normal_c=counterfactual, expected_anomaly=labels, event_id=events
    )
    reports = {}
    for name, arrays in cases.items():
        x, meta = feature_day(arrays, 0)
        scores = -bundle["pipeline"].score_samples(x)
        y = meta.label.to_numpy()
        predicted = scores >= bundle["threshold"]
        if y.sum():
            result = metrics(y, scores, bundle["threshold"])
        else:
            result = dict(
                readings=len(y),
                normal_readings=len(y),
                false_positives=int(predicted.sum()),
                false_positive_rate=float(predicted.mean()),
            )
        result["flagged_per_room"] = {
            f"temp-sensor-{n + 1:03}": int(predicted[meta.device.to_numpy() == n].sum())
            for n in range(4)
        }
        reports[name] = result
        print(name, json.dumps(result), flush=True)
    (REPORT / "stress_checks.json").write_text(json.dumps(reports, indent=2) + "\n")
    check_additional_week(bundle)


if __name__ == "__main__":
    main()
