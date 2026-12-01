"""one simulated acceptance dataset: generate, score offline, or replay through mqtt.

python -B -m scripts.simulate_test --generate
python -B -m scripts.simulate_test --score
python -B -m scripts.simulate_test --replay

stop the ordinary publisher before replay. replay lasts 30 minutes at real cadence.
expected labels stay in the local csv and are never sent as model inputs.
"""

# file flow:
# evaluate the earlier simulated acceptance dataset against saved benchmark models, outside
# the live pipeline.

import argparse
import csv
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event
from uuid import uuid4

from dotenv import load_dotenv

from backend.ingestion.devices import registered_devices
from backend.ingestion.standardizer import Standardizer

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "backend/ml/datasets/processed/third_test.csv"


def generate():
    """write one fixed-seed fixture; preserve it once created so the test stays fixed."""
    import numpy as np

    if DATASET.exists():
        raise RuntimeError("third_test.csv already exists; use --score or --replay")
    rng = np.random.default_rng(20261129)
    devices = registered_devices()
    rows = []
    stuck_value = None
    for second in range(0, 1800, 2):
        for index, (device, settings) in enumerate(devices.items()):
            normal = (
                settings["base_temperature"]
                + 0.18 * np.sin(second / 90 + index)
                + rng.normal(0, 0.015)
            )
            value, scenario = normal, "normal"
            if device == "temp-sensor-001" and 300 <= second < 360:
                value, scenario = normal + 8, "hot_spike"
            elif device == "temp-sensor-002" and 420 <= second < 540:
                value, scenario = normal - 7, "cold_offset"
            elif device == "temp-sensor-003" and 600 <= second < 780:
                value, scenario = normal + 5, "bias"
            elif device == "temp-sensor-004" and 840 <= second < 1080:
                value, scenario = normal + 5 * (second - 840) / 240, "drift"
            elif device == "temp-sensor-001" and 1140 <= second < 1440:
                if stuck_value is None:
                    stuck_value = round(normal, 3)
                value, scenario = stuck_value, "stuck"
            elif device == "temp-sensor-002" and 1500 <= second < 1620:
                value, scenario = normal + 5 * ((second - 1500) / 120) ** 2, "polynomial_drift"
            rows.append(
                {
                    "offset_seconds": second,
                    "device_id": device,
                    "temperature_c": round(value, 3),
                    "expected_anomaly": int(scenario != "normal"),
                    "scenario": scenario,
                }
            )
    DATASET.parent.mkdir(parents=True, exist_ok=True)
    with DATASET.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print("created one fixed dataset:", DATASET)
    print("3600 readings, four devices, 30 minutes; first five minutes are normal warmup")


def readings():
    with DATASET.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 3600
    assert {row["device_id"] for row in rows} == set(registered_devices())
    for row in rows:
        row["offset_seconds"] = int(row["offset_seconds"])
        row["temperature_c"] = float(row["temperature_c"])
        row["expected_anomaly"] = int(row["expected_anomaly"])
        assert row["expected_anomaly"] in {0, 1}
    return rows


def payload(row, timestamp, run_id):
    """only transport/provenance and sensor values cross mqtt; no expected answers."""
    return {
        "device_id": row["device_id"],
        "timestamp": timestamp.isoformat(),
        "metrics": {"temperature": row["temperature_c"], "units": "C"},
        "status": "active",
        "source": "fake",
        "seed_batch": "third_test_v1",
        "test_run_id": run_id,
        "test_offset_seconds": row["offset_seconds"],
    }


def score_offline(rows):
    """use the frozen intel rf without fitting or tuning anything on this fixture."""
    import joblib
    import pandas as pd
    from sklearn.metrics import (
        average_precision_score,
        confusion_matrix,
        f1_score,
        precision_score,
        recall_score,
        roc_auc_score,
    )

    from backend.ml.feature_engineering import temporal_features

    bundle = joblib.load(ROOT / "backend/ml/experiments/intel_random_forest.joblib")
    model, metadata = bundle["pipeline"], bundle["metadata"]
    anchor = pd.Timestamp("2026-11-28T12:00:00Z")
    data = pd.DataFrame(rows)
    data.index = anchor + pd.to_timedelta(data.offset_seconds, unit="s")
    data.index.name = "timestamp"
    data["device"] = data.device_id
    frames = {device: frame.copy() for device, frame in data.groupby("device")}
    features = pd.concat(
        [temporal_features(device, frame, frames) for device, frame in frames.items()]
    )
    # five minutes of unscored normal context precede the actual acceptance test.
    features = features.loc[features.offset_seconds >= 300].sort_index(kind="stable")
    probability = model.predict_proba(features[metadata["feature_columns"]])[:, 1]
    predicted = probability >= bundle["threshold"]
    expected = features.expected_anomaly.to_numpy()
    print("offline random forest transfer check; no training and no threshold changes")
    print("device ids, building and cadence differ from intel training; this tests transfer")
    print(
        json.dumps(
            {
                "evaluated_rows": len(expected),
                "precision": precision_score(expected, predicted, zero_division=0),
                "recall": recall_score(expected, predicted, zero_division=0),
                "f1": f1_score(expected, predicted, zero_division=0),
                "roc_auc": roc_auc_score(expected, probability),
                "pr_auc_ap": average_precision_score(expected, probability),
                "confusion_matrix_tn_fp_fn_tp": confusion_matrix(expected, predicted, labels=[0, 1])
                .ravel()
                .tolist(),
            },
            indent=2,
        )
    )
    features["predicted"] = predicted
    for scenario, frame in features.loc[features.expected_anomaly.eq(1)].groupby("scenario"):
        print(scenario, "recall:", round(float(frame.predicted.mean()), 4), "rows:", len(frame))


def replay(rows):
    """publish in real time; restart timestamps at now without changing durations."""
    import paho.mqtt.client as mqtt

    load_dotenv(ROOT / ".env", override=False)
    ready, accepted = Event(), []
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2, client_id="third-test-" + uuid4().hex[:12]
    )
    client.username_pw_set(
        os.environ["MQTT_PUBLISHER_USERNAME"], os.environ["MQTT_PUBLISHER_PASSWORD"]
    )
    client.tls_set(ca_certs=str(ROOT / os.environ["MQTT_CA_CERT"]))

    def connected(client, userdata, flags, reason, properties):
        accepted.append(reason == 0)
        ready.set()

    client.on_connect = connected
    try:
        client.connect(os.environ["MQTT_HOST"], int(os.environ["MQTT_PORT"]), 60)
        client.loop_start()
        if not ready.wait(10) or not accepted[0]:
            raise RuntimeError("cloud mqtt authentication failed or timed out")
        anchor, started, run_id = datetime.now(timezone.utc), time.monotonic(), uuid4().hex
        print("replay run:", run_id, "duration: 30 minutes; ctrl+c to stop")
        print("live ml still returns not_ready until the trained model is integrated")
        for row in rows:
            time.sleep(max(0, started + row["offset_seconds"] - time.monotonic()))
            message = payload(row, anchor + timedelta(seconds=row["offset_seconds"]), run_id)
            client.publish(
                "iot/sensors/" + row["device_id"] + "/temperature", json.dumps(message), qos=1
            ).wait_for_publish(timeout=10)
            if row["offset_seconds"] % 30 == 0:
                print(
                    "published:",
                    row["offset_seconds"],
                    row["device_id"],
                    row["temperature_c"],
                    flush=True,
                )
    finally:
        client.disconnect()
        client.loop_stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--generate", action="store_true")
    mode.add_argument("--score", action="store_true")
    mode.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    if args.generate:
        generate()
        return
    rows = readings()
    # exercise our real input validator on every row before allowing scoring/replay.
    standardizer = Standardizer()
    anchor = datetime(2026, 11, 28, tzinfo=timezone.utc)
    for row in rows:
        message = payload(
            row, anchor + timedelta(seconds=row["offset_seconds"]), "local-validation"
        )
        assert "expected_anomaly" not in message and "scenario" not in message
        standardizer.normalize(message, "iot/sensors/" + row["device_id"] + "/temperature")
    if args.score:
        score_offline(rows)
    else:
        replay(rows)


if __name__ == "__main__":
    main()
