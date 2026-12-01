
"""validation for incoming mqtt messages and model predictions."""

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


# define the expected temperature measurement
class Metrics(BaseModel):
    temperature: FiniteFloat  # accepts numbers and numeric strings
    units: Literal["C", "F"]  # only accepts celsius or fahrenheit

    @field_validator("temperature", mode="before")
    @classmethod
    def reject_bool(cls, value):
        # prevent true and false from being treated as numbers
        if isinstance(value, bool):
            raise ValueError("temperature cannot be a boolean")

        return value


# define the expected structure of an incoming sensor message
class SensorMessage(BaseModel):
    device_id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    timestamp: AwareDatetime  # requires timezone information
    metrics: Metrics  # validates temperature and units
    status: Literal["active", "inactive"]

    @field_validator("timestamp")
    @classmethod
    def utc_timestamp(cls, value):
        value = value.astimezone(timezone.utc)  # convert to utc

        # allow up to 60 seconds of difference ahead of the server clock
        if (value - datetime.now(timezone.utc)).total_seconds() > 60:
            raise ValueError("timestamp is more than 60 seconds in the future")

        return value


# define optional start and end times for historical queries
class TimeRange(BaseModel):
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None


# define the expected output of the anomaly detection model
class PredictionResult(BaseModel):

    # reject unexpected fields and incorrect data types
    model_config = ConfigDict(extra="forbid", strict=True)

    # indicate whether the model was able to score the reading
    status: Literal["not_ready", "insufficient_context", "scored"]

    is_anomaly: bool | None
    anomaly_score: FiniteFloat | None
    model_version: str | None

    # keep the original model decision separate from the final alert
    model_is_anomaly: bool | None = None

    # store the house average and temperature deviation
    house_average_c: FiniteFloat | None = None
    deviation_from_house_average_c: FiniteFloat | None = None
    minimum_deviation_c: FiniteFloat | None = None

    # record the alert rule and reason behind the decision
    alert_policy_version: str | None = None
    alert_reason: str | None = None

    # store the room baseline and scoring information
    baseline_c: FiniteFloat | None = None
    deviation_from_baseline_c: FiniteFloat | None = None
    baseline_frozen: bool | None = None
    score_threshold: FiniteFloat | None = None

    @model_validator(mode="after")
    def consistent_prediction(self):

        # if inference was unavailable, prediction fields must be null
        if self.status != "scored":
            if any(
                value is not None
                for value in (
                    self.is_anomaly,
                    self.anomaly_score,
                    self.model_version,
                )
            ):
                raise ValueError(
                    "unavailable predictions must have null prediction fields"
                )

        # a scored reading must contain a flag, score and model version
        elif self.is_anomaly is None or self.anomaly_score is None or not self.model_version:
            raise ValueError(
                "scored predictions require a flag, score, and model version"
            )

        return self


# convert the incoming payload into a python object
def decode_payload(payload):

    if isinstance(payload, (bytes, str)):

        # reject nan and infinity before storing data in postgres
        def invalid_constant(value):
            raise ValueError("non-finite json value")

        return json.loads(payload, parse_constant=invalid_constant)

    # check for invalid numerical values in dictionary inputs
    json.dumps(payload, allow_nan=False)

    return payload
