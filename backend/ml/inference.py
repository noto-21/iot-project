"""run the saved model without training it during live processing."""

import json
import os
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "artifacts"


# alert rule for older models; the deployed forest uses baseline_alert_decision().
def alert_decision(score, score_threshold, features):
    import math

    tolerance = float(os.getenv("IOT_ANOMALY_MIN_DEVIATION_C", "2"))
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("IOT_ANOMALY_MIN_DEVIATION_C must be a positive finite number")

    # require at least two fresh peer sensors to calculate the house average.
    peers = features.get("other_rooms_count", 0)
    peer_mean = features.get("other_rooms_average_c")
    enough = peers >= 2 and peer_mean is not None
    baseline = (features["temperature_c"] + peers * peer_mean) / (peers + 1) if enough else None
    deviation = abs(features["temperature_c"] - baseline) if enough else None
    model_flag = score >= score_threshold
    flagged = bool(model_flag and enough and deviation >= tolerance)

    # preserve the model flag, final alert decision and reason.
    return dict(
        is_anomaly=flagged,
        model_is_anomaly=model_flag,
        house_average_c=baseline,
        deviation_from_house_average_c=deviation,
        minimum_deviation_c=tolerance,
        alert_policy_version="house-average-v1",
        alert_reason="insufficient_fresh_peers"
        if not enough
        else "within_temperature_tolerance"
        if deviation < tolerance
        else "model_and_deviation"
        if flagged
        else "model_below_threshold",
    )


# combine the isolation forest prediction with the room's temperature deviation.
def baseline_alert_decision(score, score_threshold, features):
    import math

    # read the minimum deviation from settings, defaulting to 2 degrees celsius.
    tolerance = float(os.getenv("IOT_ANOMALY_MIN_DEVIATION_C", "2"))
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("IOT_ANOMALY_MIN_DEVIATION_C must be a positive finite number")

    deviation = abs(features["deviation_from_baseline_c"])
    model_flag = score >= score_threshold  # check the saved model cutoff
    flagged = bool(model_flag and deviation >= tolerance)  # both conditions must pass

    # calculate the house average for display, not for the final alert decision.
    peers = features.get("other_rooms_count", 0)
    peer_mean = features.get("other_rooms_average_c")
    house = (
        (features["temperature_c"] + peers * peer_mean) / (peers + 1)
        if peers and peer_mean is not None
        else None
    )

    # retain the final decision, baseline details and reason for the alert.
    return dict(
        is_anomaly=flagged,
        model_is_anomaly=model_flag,
        baseline_c=features["baseline_c"],
        deviation_from_baseline_c=features["deviation_from_baseline_c"],
        baseline_frozen=features.get("baseline_frozen", False),
        house_average_c=house,
        deviation_from_house_average_c=abs(features["temperature_c"] - house)
        if house is not None
        else None,
        minimum_deviation_c=tolerance,
        alert_policy_version="room-baseline-v1",
        alert_reason="within_temperature_tolerance"
        if deviation < tolerance
        else "model_and_deviation"
        if flagged
        else "model_below_threshold",
    )


def predict_placeholder(features: dict) -> dict:
    # leave prediction values empty when the model is disabled.
    return dict(status="not_ready", is_anomaly=None, anomaly_score=None, model_version=None)


def model_enabled():
    return os.getenv("IOT_MODEL_ENABLED", "false").lower() == "true"


@lru_cache(maxsize=1)  # reuse the loaded model instead of reading the file for each prediction
def load_model():
    import hashlib

    import joblib

    # check the saved model against its expected checksum before loading it.
    metadata = json.loads((ROOT / "model_metadata.json").read_text(encoding="utf-8"))
    path = ROOT / "model.joblib"
    if hashlib.sha256(path.read_bytes()).hexdigest() != metadata["sha256"]:
        raise RuntimeError("model checksum mismatch; reinstall the trusted local artifact")
    return joblib.load(path), metadata


def predict(features):
    # skip inference when the model is disabled.
    if not model_enabled():
        return predict_placeholder(features)

    import pandas as pd

    bundle, metadata = load_model()

    # require an earlier observation and an active sensor before scoring.
    if features.get("seconds_since_previous") is None or not features.get("sensor_active", True):
        return dict(
            status="insufficient_context", is_anomaly=None, anomaly_score=None, model_version=None
        )

    # select only the feature columns expected by the trained model.
    frame = pd.DataFrame([features]).reindex(columns=bundle["metadata"]["feature_columns"])
    if bundle.get("kind") == "isolation_forest":
        # wait until the room baseline and peer context are ready.
        if not features.get("baseline_ready", False):
            return dict(
                status="insufficient_context",
                is_anomaly=None,
                anomaly_score=None,
                model_version=None,
            )

        # the saved pipeline scales the features before isolation forest scores them.
        # negate the score so higher values indicate more unusual readings, not probability.
        score = float(-bundle["pipeline"].score_samples(frame.to_numpy(dtype="float32"))[0])
        decision = baseline_alert_decision(score, bundle["threshold"], features)
    else:
        # retain support for older models that use predicted probabilities.
        frame = frame.fillna(float("nan"))
        score = float(bundle["pipeline"].predict_proba(frame)[0, 1])
        decision = alert_decision(score, bundle["threshold"], features)

    # combine the model score, version and cutoff with the final alert decision.
    return (
        dict(
            status="scored",
            anomaly_score=score,
            model_version=metadata["model_version"],
            score_threshold=float(bundle["threshold"]),
        )
        | decision
    )


# feature preparation for older models, rather than the deployed baseline feature path.
def live_features(reading, history):
    import math

    import pandas as pd

    from backend.ml.feature_engineering import temporal_features

    at = pd.Timestamp(reading["timestamp"])

    # keep unique active readings within the previous ten minutes.
    unique = {
        (row["device_id"], pd.Timestamp(row["timestamp"])): row
        for row in history
        if row["reported_status"] == "active"
        and at - pd.Timedelta(seconds=600) <= pd.Timestamp(row["timestamp"]) <= at
    }
    unique[(reading["device_id"], at)] = reading  # include the current reading once

    # group measurements by device and sort them by measurement time.
    frames = {}
    for (device, stamp), row in unique.items():
        frames.setdefault(device, []).append((stamp, row["temperature_c"]))
    frames = {
        device: pd.DataFrame(rows, columns=["timestamp", "temperature_c"])
        .set_index("timestamp")
        .sort_index()
        for device, rows in frames.items()
    }

    # calculate features for the current measurement.
    result = temporal_features(reading["device_id"], frames[reading["device_id"]], frames).loc[at]

    # use none for unavailable numerical values so they can be stored as json null.
    features = {
        name: float(value) if math.isfinite(float(value)) else None
        for name, value in result.items()
    }
    return features | {
        "device": reading["device_id"],
        "sensor_active": reading["reported_status"] == "active",
    }
