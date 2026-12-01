"""publish a generated year one reading at a time; resume when restarted.

python -B data_source.py --generate-year --seed 20261202
python -B data_source.py --dry-run --limit 5
python -B data_source.py

stop with ctrl+c. default replay keeps native source intervals and a checkpoint.
--legacy explicitly selects the older two-second random-walk simulator.
"""

# file flow:
# load settings -> choose the simulation/replay mode -> connect with tls -> publish and
# acknowledge readings.

import argparse
import json
import os
import random
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Event

import paho.mqtt.client as mqtt
from dotenv import load_dotenv

from backend.ingestion.devices import registered_devices
from backend.ingestion.year_replay import replay_year

ROOT = Path(__file__).resolve().parent


def connect_publisher(config, subscriber=False):
    """load the private publisher identity and verify the cloud broker with tls."""
    broker = config["mqtt"]
    ready, accepted = Event(), []
    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
    prefix = "MQTT" if subscriber else "MQTT_PUBLISHER"
    username = os.getenv(prefix + "_USERNAME", broker.get("username"))
    password = os.getenv(prefix + "_PASSWORD", broker.get("password"))
    if username:
        client.username_pw_set(username, password)
    port = int(os.getenv("MQTT_PORT", broker.get("port", 1883)))
    if port == 8883 or os.getenv("MQTT_TLS", "").lower() == "true":
        certificate = os.getenv("MQTT_CA_CERT")
        client.tls_set(ca_certs=str(ROOT / certificate) if certificate else None)

    def connected(client, userdata, flags, reason, properties):
        accepted.append(reason == 0)
        ready.set()

    client.on_connect = connected
    try:
        client.connect(os.getenv("MQTT_HOST", broker.get("broker", "localhost")), port, 60)
        client.loop_start()
        if not ready.wait(10) or not accepted[0]:
            raise RuntimeError("mqtt authentication rejected or timed out")
        return client
    except Exception:
        client.disconnect()
        client.loop_stop()
        raise


def publish_legacy(publish, config, limit):
    """retain the original simulator for explicit comparison runs only."""
    temperatures = {key: device["base_temperature"] for key, device in registered_devices().items()}
    sent = 0
    while True:
        for device in temperatures:
            temperatures[device] = round(temperatures[device] + random.uniform(-0.5, 0.5), 2)
            message = {
                "device_id": device,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "metrics": {"temperature": temperatures[device], "units": "C"},
                "status": "active",
                "source": "fake",
                "seed_batch": "live_four_devices",
            }
            publish(f"iot/sensors/{device}/temperature", message)
            sent += 1
            if limit and sent >= limit:
                return
        time.sleep(config["sensor"].get("reading_interval", 2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--generate-year", action="store_true")
    mode.add_argument("--year", type=Path, help="override the configured year file")
    mode.add_argument("--legacy", action="store_true")
    mode.add_argument("--demo", action="store_true", help="continuous basement fault demonstration")
    parser.add_argument("--profile", choices=["model", "realistic"], default="model")
    parser.add_argument("--seed", type=int, default=20261204)
    parser.add_argument(
        "--dry-run", action="store_true", help="preview without mqtt, waiting or checkpoint changes"
    )
    parser.add_argument("--limit", type=int, help="stop after this many rows")
    parser.add_argument(
        "--restart",
        action="store_true",
        help="explicitly restart the chosen dataset from its beginning",
    )
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    load_dotenv(ROOT / ".env", override=False)
    config_path = ROOT / "ds_config.json"
    config = json.loads(config_path.read_text())
    # the laptop may simulate three rooms while the pi owns the living-room id.
    real_devices = set(filter(None, os.getenv("IOT_REAL_DEVICE_IDS", "").split(",")))
    local_living_room = os.getenv("IOT_LOCAL_LIVING_ROOM") == "true"
    if real_devices - registered_devices().keys():
        parser.error("IOT_REAL_DEVICE_IDS contains an unregistered device")
    if real_devices and (args.year or args.legacy or args.generate_year or args.dry_run):
        parser.error("real-device mode supports the live demo only")
    if args.generate_year:
        from scripts.generate_intel_year import generate

        path = generate(realistic=args.profile == "realistic", seed=args.seed, random_faults=True)
        config["simulation"] = {
            "dataset": str(path.relative_to(ROOT)).replace("\\", "/"),
            "mode": "paced_year_replay",
            "seed": args.seed,
            "profile": args.profile,
        }
        config_path.write_text(json.dumps(config, indent=4) + "\n")
        print("year prepared; run python -B data_source.py to publish while the script is on")
        return
    year = args.year or (
        Path(config["simulation"]["dataset"]) if config.get("simulation") else None
    )
    demo = (
        bool(real_devices)
        or local_living_room
        or args.demo
        or (
            not args.year
            and not args.legacy
            and config.get("simulation", {}).get("mode") == "live_fault_demo"
        )
    )
    if not demo and not args.legacy and year is None:
        parser.error("generate a year first, or explicitly choose --legacy")
    if args.dry_run:
        if args.legacy:
            parser.error("--dry-run previews a year dataset")
        replay_year(ROOT / year, limit=args.limit or 5, dry_run=True, restart=args.restart)
        return
    client = connect_publisher(config)
    control = None
    hardware_requested = Event()

    def publish(topic, message):
        result = client.publish(topic, json.dumps(message), qos=1)
        result.wait_for_publish(timeout=10)
        if not result.is_published():
            raise RuntimeError("mqtt publication not acknowledged")

    try:
        if local_living_room:
            # a second login receives commands; publisher credentials need no read access.
            control = connect_publisher(config, subscriber=True)

            def source_command(client, userdata, message):
                command = message.payload.decode("utf-8", errors="replace").strip().upper()
                if command == "ON":
                    hardware_requested.set()
                elif command == "OFF":
                    hardware_requested.clear()

            control.on_message = source_command
            subscribed = Event()
            granted = []

            def subscription_result(client, userdata, mid, codes, properties):
                granted.append(all(not code.is_failure for code in codes))
                subscribed.set()

            control.on_subscribe = subscription_result
            control.subscribe("iot/sensors/temp-sensor-001/thermostat", qos=1)
            if not subscribed.wait(10) or not granted[0]:
                raise RuntimeError("living-room control subscription rejected or timed out")
        if demo:
            from backend.ingestion.demo_source import publish_demo

            if real_devices:
                print("physical mqtt devices: " + ", ".join(sorted(real_devices)), flush=True)

            def exclusions():
                return real_devices | (
                    {"temp-sensor-001"}
                    if local_living_room and hardware_requested.is_set()
                    else set()
                )

            publish_demo(publish, args.limit, seed=args.seed, excluded_devices=exclusions)
        elif args.legacy:
            publish_legacy(publish, config, args.limit)
        else:
            print(
                "native intervals; ctrl+c pauses; next launch resumes. experimental live ml is enabled by backend configuration."
            )
            replay_year(ROOT / year, publish=publish, limit=args.limit, restart=args.restart)
    except KeyboardInterrupt:
        print("publisher paused; acknowledged progress is saved")
    finally:
        if control is not None:
            control.disconnect()
            control.loop_stop()
        client.disconnect()
        client.loop_stop()


if __name__ == "__main__":
    main()
