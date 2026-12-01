"""request real dht11 readings from the already running pi mqtt publisher."""

import json

from data_source import ROOT, connect_publisher


def request_mode(mode="hardware"):
    """publish a request; actual source must be confirmed from a later reading."""
    if mode not in {"hardware", "simulation"}:
        raise ValueError("mode must be hardware or simulation")
    # start_live.ps1 already checks .env; this helper also works independently.
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=False)
    config = json.loads((ROOT / "ds_config.json").read_text())
    client = connect_publisher(config)
    try:
        # retain the command so a reconnecting pi receives the desired mode too.
        result = client.publish(
            "iot/sensors/temp-sensor-001/thermostat",
            "ON" if mode == "hardware" else "OFF",
            qos=1,
            retain=True,
        )
        result.wait_for_publish(timeout=10)
        if not result.is_published():
            raise RuntimeError("pi hardware-mode request was not acknowledged")
    finally:
        client.disconnect()
        client.loop_stop()
    return mode


def main():
    request_mode("hardware")
    print("pi hardware mode requested; check source=hardware to confirm a real reading")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
