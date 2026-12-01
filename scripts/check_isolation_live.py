"""observe one fresh mqtt cycle and verify persisted isolation-forest detection/recovery.

run with the publisher, subscriber, api and dashboard already running.
reads synthetic ground-truth audit fields only for evaluation, never model features.
"""

# file flow:
# observe the live seeded cycle -> confirm detection and recovery -> verify persisted
# evidence and the dashboard.

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

from backend.ingestion.demo_source import DEMO_CYCLE_SECONDS, demo_plan


def main():
    load_dotenv(Path(".env"), override=False)
    headers = {"Authorization": "Bearer " + os.environ["IOT_SAMI_TOKEN"]}
    start = datetime.now(timezone.utc) - timedelta(seconds=DEMO_CYCLE_SECONDS + 30)
    report_path = Path("backend/ml/reports/room_cycles_isolation/live_verification.json")
    deadline = time.monotonic() + DEMO_CYCLE_SECONDS + 45
    announced = False
    with httpx.Client(base_url="http://127.0.0.1:8060", headers=headers, timeout=20) as api:
        while time.monotonic() < deadline:
            response = api.get("/readings", params=dict(start=start.isoformat(), limit=5000))
            response.raise_for_status()
            rows = [
                r
                for r in response.json()["items"]
                if r.get("model_version") == "room-cycles-isolation-forest-v1"
                and "expected_anomaly" in r["raw"]
            ]
            if not rows:
                time.sleep(2)
                continue
            batch = rows[-1]["raw"]["seed_batch"]
            rows = [r for r in rows if r["raw"].get("seed_batch") == batch]
            target = [r for r in rows if r["device_id"] == "temp-sensor-004"]
            bedroom = [r for r in rows if r["device_id"] == "temp-sensor-002"]
            flags = [
                r
                for r in target
                if r["is_anomaly"] is True and r["raw"]["demo_elapsed_seconds"] < DEMO_CYCLE_SECONDS
            ]
            warm_flags = [r for r in bedroom if r["is_anomaly"] is True]
            plan = demo_plan(0, rows[-1]["raw"]["simulation_seed"])["trends"]["temp-sensor-004"]
            recovery_after = plan["start"] + plan["step_seconds"] * (len(plan["offsets"]) - 1)
            recovery = [
                r
                for r in target
                if recovery_after <= r["raw"]["demo_elapsed_seconds"] < DEMO_CYCLE_SECONDS
                and r["is_anomaly"] is False
            ]
            if flags and not announced:
                print(
                    "basement detected at",
                    flags[0]["raw"]["demo_elapsed_seconds"],
                    "seconds",
                    flush=True,
                )
                announced = True
            if flags and warm_flags and recovery:
                first = flags[0]
                alerts = api.get(
                    "/alerts",
                    params=dict(device_id="temp-sensor-004", start=first["timestamp"], limit=1000),
                ).json()["items"]
                linked = any(
                    a["type"] == "anomaly"
                    and any(e["reading_id"] == first["id"] for e in a["evidence"])
                    for a in alerts
                )
                peers = [r for r in rows if r["device_id"] in {"temp-sensor-001"}]
                scored = [r for r in rows if r["prediction_status"] == "scored"]
                tp = sum(
                    r["is_anomaly"] is True and r["raw"]["expected_anomaly"] is True for r in scored
                )
                fp = sum(
                    r["is_anomaly"] is True and r["raw"]["expected_anomaly"] is False
                    for r in scored
                )
                fn = sum(
                    r["is_anomaly"] is False and r["raw"]["expected_anomaly"] is True
                    for r in scored
                )
                report = dict(
                    model_version=first["model_version"],
                    seed=first["raw"]["simulation_seed"],
                    batch=batch,
                    first_detection_seconds=first["raw"]["demo_elapsed_seconds"],
                    temperature_c=first["temperature_c"],
                    baseline_c=first["baseline_c"],
                    deviation_c=first["deviation_from_baseline_c"],
                    score=first["anomaly_score"],
                    score_threshold=first["score_threshold"],
                    linked_anomaly_alert=linked,
                    recovered_temperature_c=recovery[0]["temperature_c"],
                    recovery_seconds=recovery[0]["raw"]["demo_elapsed_seconds"],
                    bedroom_heating_detected=True,
                    stable_room_alert_readings=sum(r["is_anomaly"] is True for r in peers),
                    scored_readings=len(scored),
                    true_positive_readings=tp,
                    false_positive_readings=fp,
                    false_negative_readings=fn,
                    limitation="one synthetic live cycle; not real-world accuracy",
                )
                assert linked, "model alert evidence was not saved"
                assert report["stable_room_alert_readings"] == 0, (
                    "normal-room alerts require review"
                )
                assert report["score_threshold"] is not None
                from Webpage.data_client import snapshot

                data = snapshot()
                assert data["model_name"] == "isolation forest"
                assert len(data["rooms"]) == 4
                report["dashboard"] = "four stored sensors and isolation forest model metadata"
                report_path.write_text(json.dumps(report, indent=2) + "\n")
                print(json.dumps(report, indent=2), flush=True)
                return
            time.sleep(2)
    raise RuntimeError("a full detection/recovery cycle was not verified within the deadline")


if __name__ == "__main__":
    main()
