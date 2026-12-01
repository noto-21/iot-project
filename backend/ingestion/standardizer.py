
"""normalize sensor readings and prepare model and database inputs."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from statistics import mean

from backend.database.table_models import Reading
from backend.ingestion.validation import PredictionResult, SensorMessage


class Standardizer:
    def __init__(self, room_mapping=None, room_encoder=None):
        # map registered device ids to room names
        self.room_mapping = dict(room_mapping or {})

        # map room names to numerical values when an encoder is available
        self.room_encoder = dict(room_encoder or {})

    def normalize(self, payload: dict, topic: str) -> dict:

        # validate the required fields and data types
        message = SensorMessage.model_validate(payload)

        # ensure the device id matches the mqtt topic
        if topic != f"iot/sensors/{message.device_id}/temperature":
            raise ValueError("device id does not match topic")

        flags = []  # track changes made to the original measurement

        if isinstance(payload["metrics"]["temperature"], str):
            flags.append("numeric_string_converted")

        value = message.metrics.temperature

        # convert fahrenheit to celsius for consistent measurements
        if message.metrics.units == "F":
            value = (value - 32) * (5 / 9)
            flags.append("converted_fahrenheit")

        # classify temperature independently of the ml prediction
        # cold: <= 19, hot: >= 24.5, otherwise normal
        status = "cold" if value <= 19 else "hot" if value >= 24.5 else "normal"

        # return the normalized reading for further processing
        return dict(
            device_id=message.device_id,
            timestamp=message.timestamp.isoformat(),
            temperature_c=value,
            temperature_status=status,
            reported_status=message.status,
            quality_flags=flags,
            raw=deepcopy(payload),  # preserve the original json
            room_name=self.room_mapping.get(message.device_id),
            units="C",
            schema_version=1,
        )

    def prepare_model_input(self, normalized: dict, history=()) -> dict:

        # calculate features using the current reading and recent history
        features = _temporal_features(normalized, list(history))

        # remove the readiness label from the feature dictionary
        features.pop("feature_status", None)

        timestamp = datetime.fromisoformat(normalized["timestamp"])

        features["day_of_week"] = timestamp.weekday()
        features["room_encoded"] = self.room_encoder.get(
            normalized.get("room_name")
        )

        return features

    def prepare_database_input(self, normalized: dict, prediction: dict, features=None) -> dict:

        # validate the prediction before attaching it to the reading
        result = PredictionResult.model_validate(prediction)

        # combine the measurement, features and prediction into a database record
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

                # check whether previous readings and peer data are available
                "feature_status": "available"
                if features
                and features.get("window_reading_count", 0) > 1
                and features.get("other_rooms_count", 0) > 0
                else "insufficient_context",

                "temperature_status": normalized["temperature_status"],
                "prediction": result.model_dump(mode="json", exclude_unset=True),
            },
        )

        # convert the record into a dictionary for the database writer
        return record.model_dump(mode="json") | {
            "measured_at": record.measured_at.isoformat(),
            "received_at": record.received_at.isoformat(),

            # internal fields used during processing, not database columns
            "_event_id": normalized.get("_event_id"),
            "_room_name": normalized.get("room_name"),
        }


def _temporal_features(reading: dict, history: list[dict], window_seconds: int = 300) -> dict:

    # establish a five-minute window ending at the current measurement
    at = datetime.fromisoformat(reading["timestamp"])
    cutoff = at - timedelta(seconds=window_seconds)

    # include only active historical readings within the window
    # exclude future measurements from the calculation
    eligible = [
        row
        for row in history
        if cutoff <= datetime.fromisoformat(row["timestamp"]) <= at
        and row["reported_status"] == "active"
    ]

    # retrieve earlier readings from the same sensor
    # sort by measurement time to handle out-of-order arrivals
    own = sorted(
        [
            row
            for row in eligible
            if row["device_id"] == reading["device_id"]
            and row["timestamp"] < reading["timestamp"]
        ],
        key=lambda row: row["timestamp"],
    )

    previous = own[-1] if own else None  # latest earlier measurement

    # calculate the rolling average, including the current reading once
    values = [row["temperature_c"] for row in own] + [reading["temperature_c"]]
    average = mean(values)

    peers = {}

    # keep the latest reading from each other sensor
    # only include peer measurements up to 30 seconds old
    for row in sorted(eligible, key=lambda row: row["timestamp"]):
        age = (at - datetime.fromisoformat(row["timestamp"])).total_seconds()

        if row["device_id"] != reading["device_id"] and age <= 30:
            peers[row["device_id"]] = row["temperature_c"]

    # calculate the average temperature across available peer sensors
    baseline = mean(peers.values()) if peers else None

    # calculate the temperature change since the previous measurement
    delta = reading["temperature_c"] - previous["temperature_c"] if previous else None

    # calculate the actual time between measurements in seconds
    elapsed = (
        (at - datetime.fromisoformat(previous["timestamp"])).total_seconds()
        if previous else None
    )

    # return the calculated features and context information
    # missing historical context is represented by none rather than zero
    return {
        "temperature_c": reading["temperature_c"],
        "change_since_previous_c": delta,

        # convert temperature change per second into change per minute
        "rate_c_per_minute": delta * 60 / elapsed if elapsed else None,

        "rolling_average_c": average,
        "deviation_from_average_c": reading["temperature_c"] - average,
        "window_reading_count": len(values),
        "window_seconds": window_seconds,

        # compare the current temperature against other sensors
        "other_rooms_average_c": baseline,
        "difference_from_other_rooms_c": reading["temperature_c"] - baseline if peers else None,
        "other_rooms_count": len(peers),

        "hour_utc": at.hour,
        "feature_status": "available" if previous and peers else "insufficient_context",
    }
