"""Noah's wire format; Pydantic also documents it in OpenAPI."""
from datetime import datetime, timezone
from typing import Literal
from pydantic import BaseModel, AwareDatetime, Field, FiniteFloat, field_validator


class Metrics(BaseModel):
    temperature: FiniteFloat
    units: Literal['C', 'F']

    @field_validator('temperature', mode='before')
    @classmethod
    def reject_bool(cls, value):
        if isinstance(value, bool):
            raise ValueError('Temperature cannot be a boolean')
        return value


class SensorMessage(BaseModel):
    device_id: str = Field(pattern=r'^[A-Za-z0-9_-]+$')
    timestamp: AwareDatetime
    metrics: Metrics
    status: Literal['active', 'inactive']

    @field_validator('timestamp')
    @classmethod
    def utc_timestamp(cls, value):
        value = value.astimezone(timezone.utc)
        if (value - datetime.now(timezone.utc)).total_seconds() > 60:
            raise ValueError('Timestamp is more than 60 seconds in the future')
        return value


class TimeRange(BaseModel):
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
