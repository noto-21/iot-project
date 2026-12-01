"""one model per supabase table; mqtt messages use validation.py instead.

these classes validate python objects; the sql migration creates the actual tables.
foreign keys and uniqueness are enforced by the database, not these classes.
"""

# file flow:
# define one python schema per table; postgres remains responsible for foreign keys and
# uniqueness.

from datetime import date, datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, JsonValue


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# entity: register a sensor once and optionally assign its room.
class Device(BaseModel):
    """devices: a sensor identifier and its optional room name."""

    # reject unexpected columns rather than silently dropping a misspelled field.
    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(min_length=1)
    room_name: str | None = None
    # default_factory runs per object; a shared timestamp would incorrectly date every device alike.
    created_at: AwareDatetime = Field(default_factory=utc_now)


# entity: store each validated measurement with its receipt time and original message.
class Reading(BaseModel):
    """readings: a normalized temperature measurement and its original message."""

    model_config = ConfigDict(extra="forbid")

    # uuid is the row identifier; the database also needs measured_at for its partitioned key.
    id: UUID = Field(default_factory=uuid4)
    device_id: str = Field(min_length=1)
    measured_at: AwareDatetime
    # keep measurement and receipt times separate to identify delayed messages.
    received_at: AwareDatetime = Field(default_factory=utc_now)
    temperature_c: FiniteFloat = Field(strict=True)
    reported_status: Literal["active", "inactive"]
    # factories give every object its own list/dictionary rather than sharing mutable defaults.
    quality_flags: list[JsonValue] = Field(default_factory=list)
    raw_payload: dict[str, JsonValue]
    # processing holds standardized features and explicit prediction availability.
    # Standardizer.prepare_database_input constructs this metadata before writing.
    processing: dict[str, JsonValue] = Field(default_factory=dict)


# entity: describe a hot, cold, or future anomaly event.
class Alert(BaseModel):
    """alerts: a threshold or future model event linked through alert_readings."""

    model_config = ConfigDict(extra="forbid")

    id: UUID = Field(default_factory=uuid4)
    # anomaly is reserved for the future model; no prediction is produced here.
    alert_type: Literal["hot", "cold", "anomaly"]
    message: str
    created_at: AwareDatetime = Field(default_factory=utc_now)
    resolved_at: AwareDatetime | None = None


# entity: link an alert to each supporting partitioned reading.
class AlertReading(BaseModel):
    """alert_readings: composite reading reference required by monthly partitioning."""

    model_config = ConfigDict(extra="forbid")

    # this is the junction row, not another temperature measurement or logging record.
    # one alert can point to many readings, and one reading can support several alerts.
    alert_id: UUID
    reading_id: UUID
    measured_at: AwareDatetime


# entity: record the outcome of each mqtt arrival, including rejected messages.
class IngestionEvent(BaseModel):
    """backend_internal.ingestion_events: processing outcomes, not sensor readings."""

    model_config = ConfigDict(extra="forbid")

    # callers supply a stable envelope id so retries do not count the same arrival twice.
    id: UUID
    outcome: Literal["accepted", "duplicate", "rejected"]
    received_at: AwareDatetime
    # accepted arrivals may have no reason; rejected arrivals can explain the failure.
    reason: str | None = None


# entity: cache one historical report for each completed utc calendar day.
class DailySummary(BaseModel):
    """backend_internal.daily_summaries: one updatable report per utc day."""

    model_config = ConfigDict(extra="forbid")

    # the date is the primary key: rerunning a day updates its existing summary.
    day_utc: date
    # the report contains statistics, room comparisons, quality and alert history.
    report: dict[str, JsonValue]
    updated_at: AwareDatetime = Field(default_factory=utc_now)
