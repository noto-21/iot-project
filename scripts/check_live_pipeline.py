"""explicit live acceptance check: sends marked synthetic readings through cloud mqtt.

run from the project root: python -B -m scripts.check_live_pipeline
uses only the four registered devices; leaves test evidence in supabase for review.
"""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import httpx
from dotenv import load_dotenv

from data_source import connect_publisher


def main():
    load_dotenv(Path(".env"), override=False)
    run = "fake-live-check-" + uuid4().hex[:8]
    config = json.loads(Path("ds_config.json").read_text())
    client = connect_publisher(config)
    at = datetime.now(timezone.utc)

    def publish(message):
        result = client.publish(
            f"iot/sensors/{message['device_id']}/temperature", json.dumps(message), qos=1
        )
        result.wait_for_publish(10)
        assert result.is_published(), "broker did not acknowledge publication"

    def message(device, stamp, temperature):
        return dict(
            device_id=device,
            timestamp=stamp.isoformat(),
            metrics=dict(temperature=temperature, units="C"),
            status="active",
            source="fake",
            seed_batch=run,
        )

    try:
        # ordered past history gives rolling and change features real measurement intervals.
        for i in range(16):
            stamp = at - timedelta(seconds=(16 - i) * 32)
            for sensor in range(1, 5):
                publish(message(f"temp-sensor-{sensor:03}", stamp, 22.0 + sensor * 0.02))
        fault = message("temp-sensor-001", at, 31.0)
        publish(fault)
        publish(fault)  # qos redelivery must not create a second reading or alert.
        invalid = client.publish("iot/sensors/temp-sensor-001/temperature", "invalid-json", qos=1)
        invalid.wait_for_publish(10)
    finally:
        client.disconnect()
        client.loop_stop()

    headers = {"Authorization": "Bearer " + os.environ["IOT_SAMI_TOKEN"]}
    with httpx.Client(base_url="http://127.0.0.1:8060", headers=headers, timeout=20) as api:
        assert api.get("/health").json()["storage"]["connected"]
        deadline = time.monotonic() + 55
        row = None
        while time.monotonic() < deadline:
            response = api.get(
                "/readings",
                params={
                    "device_id": "temp-sensor-001",
                    "start": at.isoformat(),
                    "end": at.isoformat(),
                },
            )
            response.raise_for_status()
            items = response.json()["items"]
            if items:
                assert len(items) == 1, "duplicate mqtt arrival produced duplicate records"
                row = items[0]
                break
            time.sleep(2)
        assert row, "mqtt reading did not reach supabase within 55 seconds"
        assert row["raw"]["seed_batch"] == run
        assert row["prediction_status"] == "scored", row["prediction_status"]
        assert row["is_anomaly"] is True, row["anomaly_score"]
        alerts = api.get("/alerts", params={"limit": 100}).json()["items"]
        assert any(
            a["type"] == "anomaly"
            and any(e.get("reading_id") == row["id"] for e in a.get("evidence", []))
            for a in alerts
        ), "missing linked model alert"
        # api roles are checked independently of the live database-role tests.
        assert api.get("/health", headers={"Authorization": "Bearer invalid"}).status_code == 401
        assert (
            api.get(
                "/health", headers={"Authorization": "Bearer " + os.environ["IOT_NOAH_TOKEN"]}
            ).status_code
            == 403
        )
        from Webpage.data_client import snapshot

        data = snapshot()
        assert httpx.get("http://127.0.0.1:8053/_dash-layout", timeout=15).status_code == 200
        assert len(data["rooms"]) == 4
        assert data["prediction_status"] == "scored"
        assert any(a["type"] == "anomaly" for a in data["alerts"])
        report = dict(
            run=run,
            mqtt="tls/qos1 acknowledged",
            storage="persisted",
            prediction=row["prediction_status"],
            anomaly_score=row["anomaly_score"],
            model_version=row["model_version"],
            duplicate="one reading",
            anomaly_alert="linked",
            dashboard="four rooms and saved predictions",
            api_permissions="passed",
        )
        Path(".runtime/live_check.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
