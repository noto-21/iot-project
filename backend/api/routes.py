"""dashboard api: python -m uvicorn backend.api.routes:app."""

# file flow:
# create the api -> select the read repository -> attach stream and historical route groups.

from contextlib import asynccontextmanager
from datetime import timezone

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from backend.api.auth import TokenAuthenticator
from backend.api.dashboard_batch import build_router as batch_router
from backend.api.dashboard_snapshot import SnapshotQueue
from backend.api.dashboard_snapshot import build_router as snapshot_router
from backend.api.dashboard_stream import build_router as stream_router
from backend.database.connection import StorageUnavailable
from backend.database.database_read import DatabaseRead as Database
from backend.ingestion.local_spool import read_live

# sami calls these http routes; they read stored data, not the mqtt stream.
# the app factory accepts a test repository so checks never need cloud credentials.
# most routes return an "items" list; null values mean unavailable information.


def create_app(
    database: Database | None = None, authenticator: TokenAuthenticator | None = None
) -> FastAPI:
    """build an isolated app; tests inject a temporary database."""

    @asynccontextmanager
    async def lifespan(app):
        yield
        app.state.snapshots.close()

    app = FastAPI(
        lifespan=lifespan,
        title="home temperature api",
        version="0.1.0",
        description="live readings, derived features and explicit ml availability. no demo data is generated.",
    )
    app.state.database = database
    app.state.writer = database
    app.state.authenticator = authenticator

    @app.exception_handler(StorageUnavailable)
    async def unavailable(request, error):
        # 503 means the dependency is unavailable, not that there are zero readings.
        # database_session has already replaced sensitive driver errors with safe text.
        return JSONResponse(status_code=503, content={"detail": str(error)})

    def store():
        # create the real repository lazily so importing this module does not open a connection.
        if app.state.database is None:
            app.state.database = Database()
        return app.state.database

    def latest_rows():
        # database rows are sorted by measurement time, not arrival order.
        # assigning the same dictionary key replaces the older value for that device.
        reader = store()
        if isinstance(reader, Database):
            return reader.latest()
        latest = {}
        for row in reader.readings():
            latest[row["device_id"]] = row
        return list(latest.values())

    def selected(device_id, start, end):
        # validate the range before querying, then normalize offsets to utc.
        if start and end and start > end:
            raise HTTPException(422, "start must be at or before end")

        def utc(value):
            return value.astimezone(timezone.utc).isoformat() if value else None

        return store().readings(device_id, utc(start), utc(end))

    # one shared refresh queue protects postgres from repeated browser polls.
    app.state.snapshots = SnapshotQueue(store, live_reader=read_live if database is None else None)
    app.include_router(snapshot_router(app.state.snapshots))

    # both groups share the same repository and authentication dependencies.
    app.include_router(stream_router(store, latest_rows, selected))
    app.include_router(batch_router(store, latest_rows, selected))
    return app


# uvicorn imports this app when running the command in the module's opening comment.
app = create_app()
