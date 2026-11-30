"""coalesce dashboard polls into one bounded background read queue."""

import logging
from datetime import datetime, timezone
from queue import Queue
from threading import Event, Lock, Thread
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException

from backend.api.auth import require_read
from backend.database.connection import StorageUnavailable


class SnapshotQueue:
    """one worker, one pending refresh, one shared last-successful snapshot."""

    def __init__(self, store, interval=5, initial_wait=10):
        self.store = store
        self.interval = interval
        self.initial_wait = initial_wait
        self.jobs = Queue(maxsize=1)
        self.lock = Lock()
        self.ready = Event()
        self.stopping = Event()
        self.worker = None
        self.pending = False
        self.data = None
        self.updated = 0
        self.attempted = float("-inf")
        self.alert_attempted = float("-inf")
        self.failed = False

    def get(self):
        # browser tabs share this queue; repeated polls never add more work.
        with self.lock:
            if self.stopping.is_set():
                raise HTTPException(503, "dashboard worker stopped")

            if not self.pending and monotonic() - self.attempted >= self.interval:
                self.pending = True
                self.attempted = monotonic()
                self.ready.clear()
                self.jobs.put_nowait(True)

                if self.worker is None:
                    self.worker = Thread(target=self._run, daemon=True, name="dashboard-snapshot")
                    self.worker.start()

            first_read = self.data is None

        # only the first visitor waits; later visitors immediately receive cached data.
        if first_read:
            self.ready.wait(self.initial_wait)

        with self.lock:
            if self.data is None:
                raise HTTPException(503, "dashboard snapshot not ready; retry shortly")

            age = max(0, int(monotonic() - self.updated))
            return dict(
                self.data,
                cache_age_seconds=age,
                stale=self.failed or age > self.interval * 2,
                refreshing=self.pending,
            )

    def _run(self):
        while not self.stopping.is_set():
            job = self.jobs.get()
            if job is None:
                return

            try:
                reader = self.store()
                rows = reader.dashboard_readings(limit=48)
                histories = {}

                for row in rows:
                    histories.setdefault(row["device_id"], []).append(row)

                # publish temperatures before fetching optional alert history.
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

                # alert history is slower-changing and never needs full archive counts.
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

            except StorageUnavailable:
                with self.lock:
                    self.failed = True
                logging.warning("dashboard read unavailable; retaining last successful snapshot")

            except Exception as error:
                # a malformed record must not silently kill the single worker.
                with self.lock:
                    self.failed = True
                logging.error("dashboard snapshot failed: %s", type(error).__name__)

            finally:
                with self.lock:
                    self.pending = False
                    self.ready.set()
                self.jobs.task_done()

    def close(self):
        # stop on api shutdown; no new database polling survives the service lifecycle.
        self.stopping.set()
        if self.worker and self.worker.is_alive():
            if self.jobs.empty():
                self.jobs.put_nowait(None)
            self.worker.join(timeout=0.2)


def build_router(service):
    router = APIRouter(tags=["dashboard snapshot"])

    @router.get("/dashboard/snapshot", dependencies=[Depends(require_read)])
    def snapshot():
        return service.get()

    return router
