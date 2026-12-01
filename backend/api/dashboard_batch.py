"""dashboard historical routes and the daily summary update command.

run once each day: python -B -m backend.api.dashboard_batch
this updates yesterday's stored summary, not raw readings. routes stay available
through the api all day; a scheduler must invoke the update command daily.
"""

# file flow:
# serve stored history/statistics/predictions; command-line mode delegates to the completed-
# day batch updater.

from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime

from backend.api.auth import require_read
from backend.processing.batch import temperature_statistics


def build_router(store, latest_rows, selected):
    """attach routes to the application's injected read repository."""
    router = APIRouter(tags=["dashboard batch"])

    @router.get("/daily-summary", dependencies=[Depends(require_read)])
    def daily_summary(day: date):
        reader = store()
        if not hasattr(reader, "daily_summary"):
            return {
                "day_utc": str(day),
                "status": "not_generated",
                "report": None,
                "updated_at": None,
            }
        return reader.daily_summary(day)

    @router.get("/readings/recent", dependencies=[Depends(require_read)])
    def recent(device_id: str, limit: int = Query(48, ge=1, le=500)):
        reader = store()
        if hasattr(reader, "recent"):
            return {"items": reader.recent(device_id, limit)}
        return {"items": selected(device_id, None, None)[-limit:]}

    @router.get("/readings", dependencies=[Depends(require_read)])
    def readings(
        device_id: str | None = None,
        start: AwareDatetime | None = None,
        end: AwareDatetime | None = None,
        limit: int = Query(500, ge=1, le=5000),
        offset: int = Query(0, ge=0),
    ):
        rows = selected(device_id, start, end)
        # total describes the full matching set; items contains only the requested page.
        return {
            "items": rows[offset : offset + limit],
            "total": len(rows),
            "limit": limit,
            "offset": offset,
        }

    @router.get("/statistics", dependencies=[Depends(require_read)])
    def statistics(
        device_id: str | None = None,
        start: AwareDatetime | None = None,
        end: AwareDatetime | None = None,
    ):
        rows = selected(device_id, start, end)
        return temperature_statistics(rows, device_id)

    @router.get("/anomalies", dependencies=[Depends(require_read)])
    def anomalies():
        """return stored predictions; old unscored readings remain unavailable."""
        rows = latest_rows()
        scored = any(row.get("prediction_status") == "scored" for row in rows)
        return {
            "prediction_status": "scored" if scored else "not_ready",
            "reason": "experimental model; simulation evaluation only"
            if scored
            else "no scored readings yet",
            "items": [
                {
                    key: row.get(key)
                    for key in (
                        "device_id",
                        "timestamp",
                        "prediction_status",
                        "is_anomaly",
                        "anomaly_score",
                        "model_version",
                        "model_is_anomaly",
                        "house_average_c",
                        "deviation_from_house_average_c",
                        "minimum_deviation_c",
                        "alert_policy_version",
                        "alert_reason",
                        "baseline_c",
                        "deviation_from_baseline_c",
                        "baseline_frozen",
                        "score_threshold",
                        "features",
                    )
                }
                for row in rows
            ],
        }

    return router


if __name__ == "__main__":
    # reuse the tested daily upsert pipeline; no training or mqtt work happens here.
    from backend.processing.batch import main

    raise SystemExit(main())
