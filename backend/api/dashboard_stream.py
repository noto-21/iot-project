"""dashboard stream routes: current stored readings, trends, status and alerts.

these http endpoints read supabase on request; mqtt ingestion runs separately.
"""

# file flow:
# authenticate reads -> retrieve current stored data -> calculate trends, freshness and
# comparisons.

from datetime import datetime, timedelta, timezone
from statistics import mean

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime

from backend.api.auth import require_read
from backend.ml.inference import load_model, model_enabled


def trend_label(rate: float | None) -> str:
    """classify the latest rate in degrees celsius per minute."""
    # +/-0.1 degrees per minute is the current display threshold, not an ml result.
    if rate is None:
        return "insufficient_data"
    if rate > 0.1:
        return "warming"
    if rate < -0.1:
        return "cooling"
    return "stable"


def is_fresh(reading: dict, now: datetime, freshness_seconds: int) -> bool:
    """exclude old, future-dated, or explicitly inactive measurements."""
    # freshness uses when the measurement happened, not when we finally stored it.
    # receiving an old reading today does not make that measurement current.
    age = (now - datetime.fromisoformat(reading["timestamp"])).total_seconds()
    return 0 <= age <= freshness_seconds and reading["reported_status"] == "active"


def build_router(store, latest_rows, selected):
    """attach routes to the application's injected read repository."""
    router = APIRouter(tags=["dashboard stream"])

    @router.get("/health", dependencies=[Depends(require_read)])
    def health():
        """report actual development storage and unavailable integrations."""
        repository = store()
        # the fallback supports only the explicitly injected sqlite test adapter.
        # production always constructs the supabase repository and never falls back on failure.
        storage = (
            repository.health()
            if hasattr(repository, "health")
            else {
                "provider": "sqlite_development",
                "connected": True,
            }
        )
        return {
            "api": "ok",
            "storage": storage,
            "supabase": {"provider": "supabase", "connected": storage["provider"] == "supabase"},
            "model": "experimental" if model_enabled() and load_model() else "not_ready",
            "model_kind": load_model()[0].get("kind", "xgboost") if model_enabled() else None,
        }

    @router.get("/readings/latest", dependencies=[Depends(require_read)])
    def latest():
        """return the newest measurement for each known device."""
        return {
            "items": latest_rows(),
            "thresholds_c": {"cold_at_or_below": 19, "hot_at_or_above": 24.5},
        }

    @router.get("/trends", dependencies=[Depends(require_read)])
    def trends(window_minutes: int = Query(5, ge=1, le=1440)):
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)
        groups = {}
        for row in selected(None, cutoff, None):
            groups.setdefault(row["device_id"], []).append(row)
        items = []

        # rates use actual timestamp differences, even when messages arrive unevenly.
        for device, rows in groups.items():
            delta = rate = None
            if len(rows) > 1:
                # two distinct measurements are needed for a change/rate calculation.
                delta = rows[-1]["temperature_c"] - rows[-2]["temperature_c"]
                seconds = (
                    datetime.fromisoformat(rows[-1]["timestamp"])
                    - datetime.fromisoformat(rows[-2]["timestamp"])
                ).total_seconds()
                rate = delta * 60 / seconds if seconds else None
            items.append(
                {
                    "device_id": device,
                    "rolling_average_c": mean(r["temperature_c"] for r in rows),
                    "reading_count": len(rows),
                    "change_since_previous_c": delta,
                    "rate_c_per_minute": rate,
                    "trend": trend_label(rate),
                }
            )
        return {"window_minutes": window_minutes, "items": items}

    @router.get("/comparisons", dependencies=[Depends(require_read)])
    def comparisons(freshness_seconds: int = Query(30, ge=1, le=3600)):
        now = datetime.now(timezone.utc)
        rows = [r for r in latest_rows() if is_fresh(r, now, freshness_seconds)]
        items = []
        for row in rows:
            # exclude this room from its own baseline to make the difference interpretable.
            others = [r["temperature_c"] for r in rows if r["device_id"] != row["device_id"]]
            baseline = mean(others) if others else None
            items.append(
                {
                    "device_id": row["device_id"],
                    "temperature_c": row["temperature_c"],
                    "other_rooms_average_c": baseline,
                    "difference_from_other_rooms_c": row["temperature_c"] - baseline
                    if others
                    else None,
                }
            )
        return {
            "status": "available" if len(rows) >= 2 else "insufficient_sensors",
            "freshness_seconds": freshness_seconds,
            "house_average_c": mean(r["temperature_c"] for r in rows) if rows else None,
            "items": items,
        }

    @router.get("/alerts", dependencies=[Depends(require_read)])
    def alerts(
        device_id: str | None = None,
        start: AwareDatetime | None = None,
        end: AwareDatetime | None = None,
        limit: int = Query(100, ge=1, le=1000),
        offset: int = Query(0, ge=0),
    ):
        if start and end and start > end:
            raise HTTPException(422, "start must be at or before end")
        if hasattr(store(), "alerts"):
            # this is the production path, including seeded cloud alert records.
            return store().alerts(device_id, start, end, limit, offset)
        # reconstruct state transitions from history so a late message does not corrupt alert state.
        # the remaining implementation is only for the original sqlite dashboard tests.
        # production alerts currently record each threshold event without auto-resolution.
        events, previous = [], {}
        for row in selected(device_id, None, None):
            device, status = row["device_id"], row["temperature_status"]
            old = previous.get(device, "normal")
            if old != status:
                if old != "normal":
                    events.append(
                        dict(
                            device_id=device,
                            timestamp=row["timestamp"],
                            type=old,
                            event="resolved",
                            temperature_c=row["temperature_c"],
                        )
                    )
                if status != "normal":
                    events.append(
                        dict(
                            device_id=device,
                            timestamp=row["timestamp"],
                            type=status,
                            event="opened",
                            temperature_c=row["temperature_c"],
                        )
                    )
            previous[device] = status
        if start and end and start > end:
            raise HTTPException(422, "start must be at or before end")
        events = [
            e
            for e in events
            if (not start or datetime.fromisoformat(e["timestamp"]) >= start)
            and (not end or datetime.fromisoformat(e["timestamp"]) <= end)
        ]
        events.reverse()
        return {
            "items": events[offset : offset + limit],
            "total": len(events),
            "active_alert_count": sum(v != "normal" for v in previous.values()),
            "thresholds_c": {"cold_at_or_below": 19, "hot_at_or_above": 24.5},
        }

    @router.get("/sensors/status", dependencies=[Depends(require_read)])
    def sensors(freshness_seconds: int = Query(30, ge=1, le=3600)):
        now = datetime.now(timezone.utc)
        return {
            "freshness_seconds": freshness_seconds,
            "items": [
                {
                    "device_id": r["device_id"],
                    "last_received_at": r["received_at"],
                    "last_reading_at": r["timestamp"],
                    "seconds_since_receipt": max(
                        0, (now - datetime.fromisoformat(r["received_at"])).total_seconds()
                    ),
                    "status": "fresh" if is_fresh(r, now, freshness_seconds) else "stale",
                }
                for r in latest_rows()
            ],
        }

    @router.get("/quality", dependencies=[Depends(require_read)])
    def quality():
        """report ingestion outcomes; unsupported quality metrics remain explicit."""
        counts = store().quality()
        rows = [] if "converted_readings" in counts else store().readings()
        return {
            "accepted": counts.get("accepted", 0),
            "rejected": counts.get("rejected", 0),
            "duplicates": counts.get("duplicate", 0),
            # fake/scenario flags do not count as temperature conversions.
            "converted_readings": counts.get(
                "converted_readings",
                sum(
                    any(
                        flag in ("numeric_string_converted", "converted_fahrenheit")
                        for flag in r["quality_flags"]
                    )
                    for r in rows
                ),
            ),
            "filled_readings": 0,
            # gap detection is not implemented, so zero would incorrectly imply no gaps.
            "missing_readings": None,
            "missing_readings_status": "not_implemented",
            "scope": "stored readings and recorded ingestion events",
        }

    return router
