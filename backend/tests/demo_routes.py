"""dashboard api: python -m uvicorn backend.api.routes:app."""

# file flow:
# attach fake-data routes only to the isolated authorization test app; production does not
# expose them.

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import ConfigDict, Field

from backend.api.auth import require_read, require_write
from backend.database.database_read import DatabaseRead as Database
from backend.database.database_write import DatabaseWrite
from backend.ingestion.subscriber import Subscriber, envelope
from backend.ingestion.validation import SensorMessage

# sami calls these http routes; they read stored data, not the mqtt stream.
# the app factory accepts a test repository so checks never need cloud credentials.
# most routes return an "items" list; null values mean unavailable information.


fake_router = APIRouter(prefix="/fake", tags=["fake readings"])


class FakeSensorMessage(SensorMessage):
    """write only to the reserved fake device namespace; client roles are not accepted."""

    model_config = ConfigDict(extra="forbid")
    device_id: str = Field(pattern=r"^fake-[a-z0-9][a-z0-9-]{0,63}$")


def repository(request: Request):
    if request.app.state.database is None:
        request.app.state.database = Database()
    return request.app.state.database


@fake_router.get("/readings", dependencies=[Depends(require_read)])
def read_fake_readings(
    database: Annotated[Database, Depends(repository)],
    device_id: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    if device_id is not None and not device_id.startswith("fake-"):
        raise HTTPException(422, "this route accepts only fake device ids")
    # both the namespace and marker must match; other stored data is never returned here.
    rows = [
        row
        for row in database.readings(device_id=device_id)
        if row["device_id"].startswith("fake-") and row["raw"].get("source") == "fake"
    ]
    return {
        "source": "fake",
        "items": rows[offset : offset + limit],
        "total": len(rows),
        "limit": limit,
        "offset": offset,
    }


def write_repository(request: Request):
    """keep the write connection separate from dashboard read connections."""
    if request.app.state.writer is None:
        request.app.state.writer = DatabaseWrite()
    return request.app.state.writer


@fake_router.post("/readings", status_code=201, dependencies=[Depends(require_write)])
def write_fake_reading(
    message: FakeSensorMessage,
    database: Annotated[Database, Depends(repository)],
    writer: Annotated[DatabaseWrite, Depends(write_repository)],
):
    # mark fake provenance on the server, then reuse the real processing/storage path.
    # the response is a write receipt, not a way for a write-only user to read history.
    payload = message.model_dump(mode="json")
    payload["source"] = "fake"
    payload["seed_batch"] = "api_demo_v1"
    result = Subscriber(database, writer).process_batch(
        [envelope(payload, f"iot/sensors/{message.device_id}/temperature")]
    )
    return {
        "source": "fake",
        "accepted": result["accepted"],
        "duplicates": result["duplicates"],
        "rejected": result["rejected"],
        "prediction_status": "not_ready",
    }


def create_demo_app(database=None, authenticator=None):
    from backend.api.routes import create_app

    app = create_app(database, authenticator)
    app.include_router(fake_router)
    return app
