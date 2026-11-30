"""server-side read adapter; the dashboard token never reaches browser storage."""

# file flow:
# keep the read token server-side -> fetch independent endpoints together -> assemble a
# display-only snapshot.

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from time import monotonic

import httpx
from dotenv import load_dotenv

from backend.ingestion.devices import registered_devices

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)
API = "http://127.0.0.1:8060"
ALERT_LOCK = Lock()
ALERT_CACHE = {}  # recent alerts are secondary information, not part of the live sensor poll.


def recent_alerts(client, now):
    """refresh bounded alert history at most once per 30 seconds per api identity."""
    token = os.environ["IOT_SAMI_TOKEN"]
    with ALERT_LOCK:
        cached = ALERT_CACHE.get(token)
        if cached and monotonic() - cached["checked"] < 30:
            return cached["items"], cached["updated_at"]
        try:
            response = client.get(
                "/alerts",
                params={"limit": 8, "start": (now - timedelta(minutes=10)).isoformat()},
                timeout=5,
            )
            response.raise_for_status()
            items = response.json()["items"]
            updated_at = datetime.now(timezone.utc).isoformat()
        except (httpx.HTTPError, KeyError, ValueError):
            items = cached["items"] if cached else []
            updated_at = cached["updated_at"] if cached else None
        ALERT_CACHE[token] = dict(items=items, updated_at=updated_at, checked=monotonic())
        return items, updated_at


def snapshot():
    """adapt real route responses to the existing preview's display format."""
    now = datetime.now(timezone.utc)
    headers = {"Authorization": "Bearer " + os.environ["IOT_SAMI_TOKEN"]}
    with httpx.Client(base_url=API, headers=headers, timeout=20) as client:

        def read(path, **params):
            response = client.get(path, params=params)
            response.raise_for_status()
            return response.json()

        # keep full-archive quality totals out of the two-second live poll.
        with ThreadPoolExecutor(max_workers=6) as pool:
            latest_request = pool.submit(read, "/readings/latest")
            alerts_request = pool.submit(recent_alerts, client, now)
            histories = {
                device: pool.submit(read, "/readings/recent", device_id=device, limit=48)
                for device in registered_devices()
            }
            latest = latest_request.result()["items"]
            alerts, alerts_updated_at = alerts_request.result()
            recent = {device: request.result()["items"] for device, request in histories.items()}

        now = datetime.now(timezone.utc)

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
        "alerts_updated_at": alerts_updated_at,
    }
