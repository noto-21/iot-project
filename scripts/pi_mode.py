"""request real dht11 readings from the already running pi mqtt publisher."""

import time

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

from data.data_source import (
    BROKER,
    CA_CERT,
    CONTROL_TOPIC,
    PORT,
    PUB_PASSWORD,
    PUB_USERNAME,
    configure_tls,
    resolve_ca_cert,
)


def main():
    if not BROKER:
        raise RuntimeError("MQTT_HOST is not set in .env or ds_config.json")

    state = {"connected": False}

    def on_connect(client, userdata, flags, reason_code, properties=None):
        state["connected"] = not reason_code.is_failure
        if reason_code.is_failure:
            print(f"[PUB] Connection refused: {reason_code}")

    client = mqtt.Client(
        client_id="pi-mode-publisher",
        callback_api_version=CallbackAPIVersion.VERSION2,
    )
    if PUB_USERNAME and PUB_PASSWORD:
        client.username_pw_set(PUB_USERNAME, PUB_PASSWORD)
    configure_tls(client, resolve_ca_cert(CA_CERT))
    client.on_connect = on_connect
    client.connect(BROKER, PORT, 60)
    client.loop_start()

    try:
        deadline = time.time() + 10
        while not state["connected"] and time.time() < deadline:
            time.sleep(0.1)
        if not state["connected"]:
            raise RuntimeError("could not connect to the MQTT broker")

        # retain the command so a reconnecting pi receives the desired mode too.
        result = client.publish(CONTROL_TOPIC, "ON", qos=1, retain=True)
        result.wait_for_publish(timeout=10)
        if not result.is_published():
            raise RuntimeError("pi hardware-mode request was not acknowledged")
        print("pi hardware mode requested; check source=hardware to confirm a real reading")
    finally:
        client.loop_stop()
        client.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
