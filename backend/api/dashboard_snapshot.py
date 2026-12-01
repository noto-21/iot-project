"""combine live readings and cached cloud history for dashboard requests."""

import logging
from datetime import datetime, timezone
from queue import Queue
from threading import Event, Lock, Thread
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException

from backend.api.auth import require_read
from backend.database.connection import StorageUnavailable


class SnapshotQueue:
    """share one refresh worker and the latest successful cloud snapshot."""

    def __init__(self, store, interval=5, initial_wait=10, live_reader=None):
        self.store = store
        self.live_reader = live_reader
        self.interval = interval
        self.initial_wait = initial_wait
        self.jobs = Queue(maxsize=1)  # allow only one queued refresh
        self.lock = Lock()  # protect shared data from concurrent requests
        self.ready = Event()
        self.stopping = Event()
        self.worker = None
        self.pending = False
        self.data = None  # last successful cloud snapshot
        self.updated = 0
        self.attempted = float("-inf")
        self.alert_attempted = float("-inf")
        self.failed = False

    def get(self):
        # read current measurements from the local cache
        live = self.live_reader() if self.live_reader else []

        # share one refresh across browser requests instead of querying per request
        with self.lock:
            if self.stopping.is_set():
                raise HTTPException(503, "dashboard worker stopped")

            # request a refresh only when no job is pending and the interval has passed
            if not self.pending and monotonic() - self.attempted >= self.interval:
                self.pending = True
                self.attempted = monotonic()
                self.ready.clear()
                self.jobs.put_nowait(True)

                if self.worker is None:
                    self.worker = Thread(target=self._run, daemon=True, name="dashboard-snapshot")
                    self.worker.start()

            first_read = self.data is None

        # wait briefly only when neither cloud history nor local readings are available
        if first_read and not live:
            self.ready.wait(self.initial_wait)

        with self.lock:
            if self.data is None and not live:
                raise HTTPException(503, "dashboard snapshot not ready; retry shortly")

            # report how old the cached history is and whether a refresh is running
            age = max(0, int(monotonic() - self.updated)) if self.data else None
            data = dict(
                self.data
                or dict(
                    latest=[], histories={}, alerts=[], alerts_updated_at=None, generated_at=None
                ),
                cache_age_seconds=age,
                stale=self.failed or age is None or age > self.interval * 2,
                refreshing=self.pending,
            )

        # start with the latest readings already stored in postgres
        latest = {row["device_id"]: dict(row, storage_status="persisted") for row in data["latest"]}
        now = datetime.now(timezone.utc)
        live_available = False

        # use a local reading when it is newer than the stored reading for that device
        for row in live:
            age_seconds = (now - datetime.fromisoformat(row["timestamp"])).total_seconds()
            live_available |= 0 <= age_seconds <= 120  # check for recent live data
            existing = latest.get(row["device_id"])
            if existing is None or row["timestamp"] > existing["timestamp"]:
                latest[row["device_id"]] = dict(row, storage_status="pending_cloud")

        # keep the time of the cloud snapshot separate from the live update time
        data["latest"] = list(latest.values())
        data["live_available"] = live_available
        data["history_updated_at"] = data["generated_at"]
        if live_available:
            data["generated_at"] = max(row["received_at"] for row in live)
        return data

    def _run(self):
        # process cloud refreshes in the background
        while not self.stopping.is_set():
            job = self.jobs.get()
            if job is None:
                return

            try:
                reader = self.store()
                rows = reader.dashboard_readings(limit=48)  # limit history per sensor
                histories = {}

                # group historical measurements by device
                for row in rows:
                    histories.setdefault(row["device_id"], []).append(row)

                # publish temperature history before fetching alerts
                with self.lock:
                    old = self.data or {}
                    self.data = dict(
                        latest=[history[-1] for history in histories.values()],
                        histories=histories,
                        generated_at=datetime.now(timezone.utc).isoformat(),
                        alerts=old.get("alerts", []),
                        alerts_updated_at=old.get("alerts_updated_at"),
                    )
                    self.updated = monotonic()
                    self.failed = False
                    self.ready.set()

                # refresh alert history no more often than every 30 seconds
                if monotonic() - self.alert_attempted >= 30:
                    self.alert_attempted = monotonic()
                    try:
                        alerts = reader.dashboard_alerts()
                    except StorageUnavailable:
                        logging.warning(
                            "dashboard alert history unavailable; retaining cached alerts"
                        )
                    else:
                        with self.lock:
                            self.data = dict(
                                self.data,
                                alerts=alerts,
                                alerts_updated_at=datetime.now(timezone.utc).isoformat(),
                            )

            # keep the last successful snapshot if a cloud read fails
            except StorageUnavailable:
                with self.lock:
                    self.failed = True
                logging.warning("dashboard read unavailable; retaining last successful snapshot")

            except Exception as error:
                # mark the refresh as failed without stopping the worker
                with self.lock:
                    self.failed = True
                logging.error("dashboard snapshot failed: %s", type(error).__name__)

            finally:
                # release the refresh slot and notify any waiting requests
                with self.lock:
                    self.pending = False
                    self.ready.set()
                self.jobs.task_done()

    def close(self):
        # signal the worker to stop when the api shuts down
        self.stopping.set()
        if self.worker and self.worker.is_alive():
            if self.jobs.empty():
                self.jobs.put_nowait(None)
            self.worker.join(timeout=0.2)


def build_router(service):
    router = APIRouter(tags=["dashboard snapshot"])

    # check read permission before returning the shared dashboard snapshot
    @router.get("/dashboard/snapshot", dependencies=[Depends(require_read)])
    def snapshot():
        return service.get()

    return router
