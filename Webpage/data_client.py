"""server-side read adapter; the dashboard token never reaches browser storage."""

# file flow:
# keep the read token server-side -> fetch independent endpoints together -> assemble a
# display-only snapshot.

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

from backend.ingestion.devices import registered_devices

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)
API = "http://127.0.0.1:8060"


def snapshot():
    """adapt real route responses to the existing preview's display format."""
    now = datetime.now(timezone.utc)
    headers = {"Authorization": "Bearer " + os.environ["IOT_SAMI_TOKEN"]}
    with httpx.Client(base_url=API, headers=headers, timeout=20) as client:

        def read(path, **params):
            response = client.get(path, params=params)
            response.raise_for_status()
            return response.json()

        # independent read requests run together, so seven network waits do not
        # accumulate into a ten-second dashboard refresh.
        with ThreadPoolExecutor(max_workers=7) as pool:
            latest_request = pool.submit(read, "/readings/latest")
            quality_request = pool.submit(read, "/quality")
            alerts_request = pool.submit(read, "/alerts", limit=20)
            histories = {
                device: pool.submit(read, "/readings/recent", device_id=device, limit=48)
                for device in registered_devices()
            }
            latest = latest_request.result()["items"]
            quality = quality_request.result()
            alerts = alerts_request.result()["items"]
            recent = {device: request.result()["items"] for device, request in histories.items()}

        # adapt saved prediction fields; this server does not make a second prediction.
        anomalies = {
            "prediction_status": "scored"
            if any(row.get("prediction_status") == "scored" for row in latest)
            else "not_ready"
        }

        # one display object per registered sensor, retaining its real measurement age.
        rooms = []
        for row in latest:
            # fetch recent history per device so a busy sensor cannot hide another's readings.
            history = recent.get(row["device_id"], [])
            # old seeded sensors still show their last known value and a stale status.
            history = history[-48:] or [row]
            age = max(0, int((now - datetime.fromisoformat(row["timestamp"])).total_seconds()))
            rooms.append(
                {
                    "device_id": row["device_id"],
                    "name": row["room_name"] or row["device_id"],
                    "temperature_c": row["temperature_c"],
                    "status": row["temperature_status"],
                    "age_seconds": age,
                    "fresh": age <= 120 and row["reported_status"] == "active",
                    "history": history,
                    "prediction_status": row.get("prediction_status", "not_ready"),
                    "is_anomaly": row.get("is_anomaly"),
                    "anomaly_score": row.get("anomaly_score"),
                    "model_is_anomaly": row.get("model_is_anomaly"),
                    "house_average_c": row.get("house_average_c"),
                    "deviation_from_house_average_c": row.get("deviation_from_house_average_c"),
                    "minimum_deviation_c": row.get("minimum_deviation_c"),
                    "alert_reason": row.get("alert_reason"),
                    "baseline_c": row.get("baseline_c"),
                    "deviation_from_baseline_c": row.get("deviation_from_baseline_c"),
                    "baseline_frozen": row.get("baseline_frozen"),
                    "score_threshold": row.get("score_threshold"),
                    "model_version": row.get("model_version"),
                }
            )

    # the browser receives display data only. the bearer token remains on this server.
    return {
        "source": "cloud mqtt → supabase → dashboard api",
        "generated_at": now.isoformat(),
        "model_name": "isolation forest"
        if any("isolation" in (r.get("model_version") or "") for r in latest)
        else "warming up",
        "rooms": rooms,
        "prediction_status": anomalies["prediction_status"],
        "is_anomaly": None,
        "anomaly_score": None,
        "alerts": [
            {
                "time": item["timestamp"][11:19],
                "room": ", ".join(
                    next(
                        (
                            r["room_name"] or r["device_id"]
                            for r in latest
                            if r["device_id"] == e["device_id"]
                        ),
                        e["device_id"],
                    )
                    for e in item.get("evidence", [])
                ),
                "type": item["type"],
                "message": item["message"],
            }
            for item in alerts
        ],
        "quality": {
            key: quality[key]
            for key in ("accepted", "rejected", "duplicates", "converted_readings")
        },
    }
