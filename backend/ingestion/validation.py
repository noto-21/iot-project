"""Validation for Noah's incoming MQTT messages."""

# file flow:
# check message types and timestamps -> reject invalid json -> validate the prediction
# contract separately.

import json
from datetime import datetime, timezone
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    field_validator,
    model_validator,
)


# STEP 1: Define the expected structure of sensor measurements.
class Metrics(BaseModel):
    # Accept valid numerical temperatures.
    # Convert numeric strings into numbers automatically.
    # Reject infinity and NaN (Not a Number).
    temperature: FiniteFloat

    # Only accept Celsius or Fahrenheit.
    units: Literal["C", "F"]

    # Perform an additional check before converting the temperature.
    @field_validator("temperature", mode="before")
    @classmethod
    def reject_bool(cls, value):

        # Reject True and False as temperature values.
        # Python normally treats booleans as numerical values.
        if isinstance(value, bool):
            raise ValueError("temperature cannot be a boolean")

        return value


# STEP 2: Define the expected structure of the incoming JSON message.
class SensorMessage(BaseModel):
    # Only allow letters, numbers, underscores and hyphens.
    device_id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")

    # Require a timestamp containing timezone information.
    timestamp: AwareDatetime

    # Validate temperature and units using the Metrics class.
    metrics: Metrics

    # Only accept the two supported sensor statuses.
    status: Literal["active", "inactive"]

    # STEP 3: Validate and standardize the timestamp.
    @field_validator("timestamp")
    @classmethod
    def utc_timestamp(cls, value):

        # Convert all timestamps to the UTC timezone.
        value = value.astimezone(timezone.utc)

        # Reject timestamps more than 60 seconds in the future.
        # Allow minor differences between sensor and server clocks.
        if (value - datetime.now(timezone.utc)).total_seconds() > 60:
            raise ValueError("timestamp is more than 60 seconds in the future")

        # Return the standardized timestamp.
        return value


# STEP 4: Define an optional time range for database queries.
class TimeRange(BaseModel):
    # Optional starting timestamp.
    start: AwareDatetime | None = None

    # Optional ending timestamp.
    end: AwareDatetime | None = None


class PredictionResult(BaseModel):
    """validate model output separately from raw sensor input and database records."""

    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["not_ready", "insufficient_context", "scored"]
    is_anomaly: bool | None
    anomaly_score: FiniteFloat | None
    model_version: str | None
    # raw model output and the separate dashboard alert rule remain auditable.
    model_is_anomaly: bool | None = None
    house_average_c: FiniteFloat | None = None
    deviation_from_house_average_c: FiniteFloat | None = None
    minimum_deviation_c: FiniteFloat | None = None
    alert_policy_version: str | None = None
    alert_reason: str | None = None
    baseline_c: FiniteFloat | None = None
    deviation_from_baseline_c: FiniteFloat | None = None
    baseline_frozen: bool | None = None
    score_threshold: FiniteFloat | None = None

    @model_validator(mode="after")
    def consistent_prediction(self):
        if self.status != "scored":
            if any(
                value is not None
                for value in (self.is_anomaly, self.anomaly_score, self.model_version)
            ):
                raise ValueError("unavailable predictions must have null prediction fields")
        elif self.is_anomaly is None or self.anomaly_score is None or not self.model_version:
            raise ValueError("scored predictions require a flag, score, and model version")
        return self


def decode_payload(payload):
    """reject non-json values, including nan/infinity hidden in extra raw fields."""
    if isinstance(payload, (bytes, str)):
        # python accepts nan/infinity by default, but postgres json does not.
        # reject them before a bad raw field can make an entire write batch fail.

        def invalid_constant(value):
            raise ValueError("non-finite json value")

        return json.loads(payload, parse_constant=invalid_constant)
    # dictionary inputs occur in tests. serialization checks their nested values too.
    json.dumps(payload, allow_nan=False)
    return payload
