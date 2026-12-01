"""observe the real sensor at the broker: python -B -m scripts.watch_sensor."""

import argparse
import os
from pathlib import Path
from threading import Event

import paho.mqtt.client as mqtt
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=30)
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("seconds must be positive")

    load_dotenv(ROOT / ".env", override=False)
    required = ("MQTT_HOST", "MQTT_USERNAME", "MQTT_PASSWORD")
    if any(not os.getenv(key) for key in required):
        parser.error("set MQTT_HOST, MQTT_USERNAME and MQTT_PASSWORD in .env")

    # a separate observer never takes the pipeline subscriber's client identity.
    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
    client.username_pw_set(os.environ["MQTT_USERNAME"], os.environ["MQTT_PASSWORD"])
    certificate = os.getenv("MQTT_CA_CERT")
    client.tls_set(ca_certs=str(ROOT / certificate) if certificate else None)
    received = Event()

    def connected(client, userdata, flags, reason, properties):
        if reason != 0:
            print("mqtt connection rejected", flush=True)
            return
        client.subscribe("iot/sensors/temp-sensor-001/temperature", qos=1)
        print("connected; waiting for living-room messages", flush=True)

    def message(client, userdata, msg):
        # retained messages prove stored broker data, not a fresh pi publication.
        print(
            "retained" if msg.retain else "received",
            msg.topic,
            msg.payload.decode("utf-8", errors="replace"),
            flush=True,
        )
        if not msg.retain:
            received.set()

    client.on_connect = connected
    client.on_message = message
    try:
        client.connect(os.environ["MQTT_HOST"], int(os.getenv("MQTT_PORT", "8883")), 60)
        client.loop_start()
        received.wait(args.seconds)
    except (OSError, mqtt.WebsocketConnectionError):
        print("mqtt connection failed; check network, tls and broker settings")
        return 1
    finally:
        client.disconnect()
        client.loop_stop()
    if not received.is_set():
        print(
            "no fresh living-room message received; check the pi publisher and broker permissions"
        )
        return 1
    print("broker delivery verified; this does not verify database persistence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
