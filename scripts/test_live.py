"""send labeled mqtt checks and verify persisted validation/conversion results.

run from the project root: python -B -m scripts.test_live
the subscriber and api must already be running. test records stay marked source=fake.
"""

# file flow:
# send marked mqtt validation/conversion probes -> check their stored results using the
# authenticated api.

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Event

import httpx
import paho.mqtt.client as mqtt
from dotenv import load_dotenv

from backend.database.connection import connect


def main():
    root = Path(__file__).resolve().parents[1]
    load_dotenv(root / ".env", override=False)
    device = "temp-sensor-001"
    topic = f"iot/sensors/{device}/temperature"
    timestamp = datetime.now(timezone.utc).isoformat()
    payload = {
        "device_id": device,
        "timestamp": timestamp,
        "metrics": {"temperature": "86", "units": "F"},
        "status": "active",
        "source": "fake",
        "seed_batch": "live_e2e_check",
    }
    ready = Event()
    accepted = []
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.username_pw_set(
        os.environ["MQTT_PUBLISHER_USERNAME"], os.environ["MQTT_PUBLISHER_PASSWORD"]
    )
    client.tls_set(ca_certs=str(root / os.environ["MQTT_CA_CERT"]))

    def on_connect(client, userdata, flags, reason, properties):
        accepted.append(reason == 0)
        ready.set()

    client.on_connect = on_connect
    try:
        client.connect(os.environ["MQTT_HOST"], int(os.environ["MQTT_PORT"]), 30)
        client.loop_start()
        if not ready.wait(10) or not accepted[0]:
            raise RuntimeError("publisher authentication failed or timed out")
        # publish the same valid reading twice: one stored reading, one duplicate outcome.
        for message in (
            payload,
            payload,
            payload | {"metrics": {"temperature": None, "units": "C"}},
        ):
            client.publish(topic, json.dumps(message), qos=1).wait_for_publish(timeout=10)
        deadline = time.monotonic() + 25
        with httpx.Client(
            timeout=15, headers={"Authorization": "Bearer " + os.environ["IOT_SAMI_TOKEN"]}
        ) as api:
            while time.monotonic() < deadline:
                response = api.get(
                    "http://127.0.0.1:8060/readings",
                    params={"device_id": device, "start": timestamp},
                )
                response.raise_for_status()
                rows = response.json()["items"]
                if rows:
                    break
                time.sleep(1)
            else:
                raise RuntimeError("test reading did not reach database/api within 25 seconds")
            matching = [row for row in rows if row["timestamp"] == timestamp]
            assert len(matching) == 1, "duplicate reading was stored"
            row = matching[0]
            assert row["temperature_c"] == 30.0
            assert row["raw"]["metrics"]["temperature"] == "86"
            assert "converted_fahrenheit" in row["quality_flags"]
            assert row["prediction_status"] == "not_ready"
            assert row["features"] is not None
            alerts = api.get("http://127.0.0.1:8060/alerts", params={"device_id": device})
            alerts.raise_for_status()
            assert alerts.json()["items"][0]["type"] == "hot"
        with connect("read") as connection:
            outcomes = dict(
                connection.execute(
                    "select outcome,count(*) from backend_internal.ingestion_events "
                    "where received_at >= %s group by outcome",
                    (timestamp,),
                ).fetchall()
            )
        assert outcomes.get("duplicate", 0) >= 1
        assert outcomes.get("rejected", 0) >= 1
        print("passed: cloud mqtt delivery, validation, fahrenheit conversion, raw preservation,")
        print(
            "features, ml placeholder, supabase storage, duplicate handling, rejection, alerts and api reads"
        )
        print("test device:", device)
    finally:
        client.disconnect()
        client.loop_stop()


if __name__ == "__main__":
    main()
