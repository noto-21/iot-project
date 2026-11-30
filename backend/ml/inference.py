"""run the frozen experimental model; training never runs in the subscriber."""

# file flow:
# verify and cache the saved model -> check context -> score features -> apply a separate
# alert tolerance.

import json
import os
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "artifacts"


# compatibility policy for earlier models and rollback comparisons.
# the deployed isolation forest uses baseline_alert_decision below.
def alert_decision(score, score_threshold, features):
    """apply a transparent alert rule after prediction; never change the raw model score."""
    import math

    tolerance = float(os.getenv("IOT_ANOMALY_MIN_DEVIATION_C", "2"))
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("IOT_ANOMALY_MIN_DEVIATION_C must be a positive finite number")
    peers = features.get("other_rooms_count", 0)
    peer_mean = features.get("other_rooms_average_c")
    enough = peers >= 2 and peer_mean is not None
    baseline = (features["temperature_c"] + peers * peer_mean) / (peers + 1) if enough else None
    deviation = abs(features["temperature_c"] - baseline) if enough else None
    model_flag = score >= score_threshold
    flagged = bool(model_flag and enough and deviation >= tolerance)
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


def baseline_alert_decision(score, score_threshold, features):
    """combine the raw forest decision with deviation from this room's frozen baseline."""
    import math

    tolerance = float(os.getenv("IOT_ANOMALY_MIN_DEVIATION_C", "2"))
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("IOT_ANOMALY_MIN_DEVIATION_C must be a positive finite number")

    # a high raw score and a meaningful temperature deviation are separate conditions.
    deviation = abs(features["deviation_from_baseline_c"])
    model_flag = score >= score_threshold
    flagged = bool(model_flag and deviation >= tolerance)

    # house average is displayed as context; the alert uses this room's baseline.
    peers = features.get("other_rooms_count", 0)
    peer_mean = features.get("other_rooms_average_c")
    house = (
        (features["temperature_c"] + peers * peer_mean) / (peers + 1)
        if peers and peer_mean is not None
        else None
    )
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
    """represent a disabled model honestly, without inventing normal predictions."""
    return dict(status="not_ready", is_anomaly=None, anomaly_score=None, model_version=None)


def model_enabled():
    return os.getenv("IOT_MODEL_ENABLED", "false").lower() == "true"


@lru_cache(maxsize=1)
def load_model():
    """load only the trusted local artifact, never incoming mqtt content."""
    import hashlib

    import joblib

    # verify the trusted local artifact before joblib deserializes its contents.
    metadata = json.loads((ROOT / "model_metadata.json").read_text(encoding="utf-8"))
    path = ROOT / "model.joblib"
    if hashlib.sha256(path.read_bytes()).hexdigest() != metadata["sha256"]:
        raise RuntimeError("model checksum mismatch; reinstall the trusted local artifact")
    return joblib.load(path), metadata


def predict(features):
    """apply saved preprocessing and the validation-selected decision threshold."""
    if not model_enabled():
        return predict_placeholder(features)

    import pandas as pd

    bundle, metadata = load_model()
    # a previous observation is required before interpreting changes or flatlines.
    # missing peers use the fitted training imputer, never a made-up zero.
    if features.get("seconds_since_previous") is None or not features.get("sensor_active", True):
        return dict(
            status="insufficient_context", is_anomaly=None, anomaly_score=None, model_version=None
        )

    # select only saved feature columns: labels and transport metadata stay outside ml.
    frame = pd.DataFrame([features]).reindex(columns=bundle["metadata"]["feature_columns"])
    if bundle.get("kind") == "isolation_forest":
        if not features.get("baseline_ready", False):
            return dict(
                status="insufficient_context",
                is_anomaly=None,
                anomaly_score=None,
                model_version=None,
            )
        # sklearn returns lower scores for unusual points; negate for the dashboard.
        # this remains an anomaly score, not a probability.
        score = float(-bundle["pipeline"].score_samples(frame.to_numpy(dtype="float32"))[0])
        decision = baseline_alert_decision(score, bundle["threshold"], features)
    else:
        frame = frame.fillna(float("nan"))
        score = float(bundle["pipeline"].predict_proba(frame)[0, 1])
        decision = alert_decision(score, bundle["threshold"], features)

    # preserve the raw score/cutoff/version alongside the separate alert decision.
    return (
        dict(
            status="scored",
            anomaly_score=score,
            model_version=metadata["model_version"],
            score_threshold=float(bundle["threshold"]),
        )
        | decision
    )


def live_features(reading, history):
    """reuse training transformations on causal history, adding the current point once."""
    import math

    import pandas as pd

    from backend.ml.feature_engineering import temporal_features

    at = pd.Timestamp(reading["timestamp"])
    unique = {
        (row["device_id"], pd.Timestamp(row["timestamp"])): row
        for row in history
        if row["reported_status"] == "active"
        and at - pd.Timedelta(seconds=600) <= pd.Timestamp(row["timestamp"]) <= at
    }
    unique[(reading["device_id"], at)] = reading
    frames = {}
    for (device, stamp), row in unique.items():
        frames.setdefault(device, []).append((stamp, row["temperature_c"]))
    frames = {
        device: pd.DataFrame(rows, columns=["timestamp", "temperature_c"])
        .set_index("timestamp")
        .sort_index()
        for device, rows in frames.items()
    }
    result = temporal_features(reading["device_id"], frames[reading["device_id"]], frames).loc[at]
    # postgres json requires null instead of nan for unavailable numeric features.
    features = {
        name: float(value) if math.isfinite(float(value)) else None
        for name, value in result.items()
    }
    return features | {
        "device": reading["device_id"],
        "sensor_active": reading["reported_status"] == "active",
    }
