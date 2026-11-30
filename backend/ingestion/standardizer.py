"""normalize once, then prepare separate model and database representations.

normalization is not model inference. the model output is supplied separately.
"""

# file flow:
# normalize units/time once -> prepare model features -> merge the supplied prediction into
# database columns.

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from statistics import mean

from backend.database.table_models import Reading
from backend.ingestion.validation import PredictionResult, SensorMessage


class Standardizer:
    """share the exact transformations between future training and live inference."""

    def __init__(self, room_mapping=None, room_encoder=None):
        # room names come from devices; encoding comes from trained model metadata later.
        # an unknown category stays null instead of inventing an unstable numeric label.
        self.room_mapping = dict(room_mapping or {})
        self.room_encoder = dict(room_encoder or {})

    def normalize(self, payload: dict, topic: str) -> dict:

        # STEP 1: Validate incoming sensor data.
        # Ensure the message follows the expected schema,
        # contains required fields and has valid data types.
        message = SensorMessage.model_validate(payload)

        # STEP 2: Verify device identity consistency.
        # Ensure the device ID inside the JSON matches the MQTT topic.
        # Reject inconsistent messages before further processing.
        if topic != f"iot/sensors/{message.device_id}/temperature":
            raise ValueError("device id does not match topic")

        # STEP 3: Initialize data quality flags.
        # These flags document changes made to the original data.
        flags = []

        # Record whether a numeric string was converted into a number.
        if isinstance(payload["metrics"]["temperature"], str):
            flags.append("numeric_string_converted")

        # Retrieve the validated temperature value.
        value = message.metrics.temperature

        # STEP 4: Standardize temperature units.
        # Convert Fahrenheit to Celsius so all stored readings
        # use the same unit for queries, comparisons and ML.
        if message.metrics.units == "F":
            value = (value - 32) * (5 / 9)
            flags.append("converted_fahrenheit")

        # STEP 5: Classify the temperature using fixed thresholds.
        # Cold:   <= 19°C
        # Normal: > 19°C and < 24.5°C
        # Hot:    >= 24.5°C
        # This is rule-based classification, not ML anomaly detection.
        status = "cold" if value <= 19 else "hot" if value >= 24.5 else "normal"

        # STEP 6: Return a standardized dictionary.
        # This dictionary will be passed to the database storage layer.
        return dict(
            # Sensor identification
            device_id=message.device_id,
            # Standardized timestamp
            timestamp=message.timestamp.isoformat(),
            # Normalized temperature in Celsius
            temperature_c=value,
            # Temperature classification calculated by the backend
            temperature_status=status,
            # Original status reported by the sensor
            reported_status=message.status,
            # Record transformations performed during normalization
            quality_flags=flags,
            # Preserve the original JSON payload for auditing,
            # debugging and potential future reprocessing.
            raw=deepcopy(payload),
            # common room/unit/schema metadata; predictions belong to the later merge.
            room_name=self.room_mapping.get(message.device_id),
            units="C",
            schema_version=1,
        )

    def prepare_model_input(self, normalized: dict, history=()) -> dict:
        """return only model features, never raw json or database credentials."""
        features = _temporal_features(normalized, list(history))
        # readiness labels are metadata, not numerical estimator inputs.
        features.pop("feature_status", None)
        timestamp = datetime.fromisoformat(normalized["timestamp"])
        features["day_of_week"] = timestamp.weekday()
        features["room_encoded"] = self.room_encoder.get(normalized.get("room_name"))
        return features

    def prepare_database_input(self, normalized: dict, prediction: dict, features=None) -> dict:
        """merge prediction and features, then validate the actual postgres column names."""
        result = PredictionResult.model_validate(prediction)
        record = Reading(
            device_id=normalized["device_id"],
            measured_at=normalized["timestamp"],
            received_at=normalized.get("received_at", datetime.now(timezone.utc)),
            temperature_c=normalized["temperature_c"],
            reported_status=normalized["reported_status"],
            raw_payload=normalized["raw"],
            quality_flags=normalized["quality_flags"],
            processing={
                "schema_version": 1,
                "features": features,
                "feature_status": "available"
                if features
                and features.get("window_reading_count", 0) > 1
                and features.get("other_rooms_count", 0) > 0
                else "insufficient_context",
                "temperature_status": normalized["temperature_status"],
                "prediction": result.model_dump(mode="json", exclude_unset=True),
            },
        )
        # these two underscore fields are internal metadata, not readings table columns.
        # the writer removes them before passing the record to its pydantic table model.
        return record.model_dump(mode="json") | {
            # use one utc spelling across both representations and duplicate keys.
            "measured_at": record.measured_at.isoformat(),
            "received_at": record.received_at.isoformat(),
            "_event_id": normalized.get("_event_id"),
            "_room_name": normalized.get("room_name"),
        }


def _temporal_features(reading: dict, history: list[dict], window_seconds: int = 300) -> dict:
    """use only measurements at or before this reading, never future batch rows."""
    # example: for a reading measured at 12:05, the default window is 12:00..12:05.
    # even if the batch contains 12:06 data, it cannot influence the 12:05 features.
    at = datetime.fromisoformat(reading["timestamp"])
    cutoff = at - timedelta(seconds=window_seconds)
    eligible = [
        row
        for row in history
        if cutoff <= datetime.fromisoformat(row["timestamp"]) <= at
        and row["reported_status"] == "active"
    ]
    # separate this sensor's strictly earlier readings from the other sensors.
    # sorting by measurement time handles messages that arrived out of order.
    own = sorted(
        [
            row
            for row in eligible
            if row["device_id"] == reading["device_id"] and row["timestamp"] < reading["timestamp"]
        ],
        key=lambda row: row["timestamp"],
    )
    # "previous" means the newest earlier measurement inside the current window.
    # an old reading outside that window does not become an artificial recent baseline.
    previous = own[-1] if own else None
    values = [row["temperature_c"] for row in own] + [reading["temperature_c"]]
    # this rolling mean includes the current reading once and weights each sample equally.
    average = mean(values)
    peers = {}
    # one latest fresh value per peer prevents a fast-reporting sensor from dominating
    # the house comparison. ids currently stand in for rooms, not room-grouped sensors.
    for row in sorted(eligible, key=lambda row: row["timestamp"]):
        age = (at - datetime.fromisoformat(row["timestamp"])).total_seconds()
        if row["device_id"] != reading["device_id"] and age <= 30:
            peers[row["device_id"]] = row["temperature_c"]
    # null means "not enough information", not a measured temperature of zero.
    baseline = mean(peers.values()) if peers else None
    delta = reading["temperature_c"] - previous["temperature_c"] if previous else None
    elapsed = (
        (at - datetime.fromisoformat(previous["timestamp"])).total_seconds() if previous else None
    )
    # dividing change by real elapsed seconds handles irregular publishing intervals.
    # multiplying by 60 converts degrees/second to degrees/minute.
    # the utc hour is a simple daily-pattern feature, not the room's local hour.
    return {
        "temperature_c": reading["temperature_c"],
        "change_since_previous_c": delta,
        "rate_c_per_minute": delta * 60 / elapsed if elapsed else None,
        "rolling_average_c": average,
        "deviation_from_average_c": reading["temperature_c"] - average,
        "window_reading_count": len(values),
        "window_seconds": window_seconds,
        "other_rooms_average_c": baseline,
        "difference_from_other_rooms_c": reading["temperature_c"] - baseline if peers else None,
        "other_rooms_count": len(peers),
        "hour_utc": at.hour,
        "feature_status": "available" if previous and peers else "insufficient_context",
    }
