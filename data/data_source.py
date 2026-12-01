"""
Raspberry Pi + Arduino DHT11 sensor node for temp-sensor-001 (Living Room).
Connects to EMQX Cloud over TLS using separate publisher/subscriber logins from .env.

Subscribes to iot/sensors/<device_id>/thermostat:
- "ON"  / "pi"  -> streams live Arduino DHT11 serial readings (falls back to baseline if unplugged)
- "OFF" / "sim" -> streams simulated extreme/mock data to trigger dashboard alerts
"""

import json
import os
import random
import ssl
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from pprint import pprint as pp
from typing import Optional

import paho.mqtt.client as mqtt
from dotenv import load_dotenv
from paho.mqtt.enums import CallbackAPIVersion
from serial import Serial

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", override=False)
load_dotenv(ROOT.parent / ".env", override=False)

# Load ds_config.json
config_path = ROOT / "ds_config.json"
config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
sensor_config = config.get("sensor", {})
mqtt_config = config.get("mqtt", {})

# Sensor settings
DEVICE_ID = sensor_config.get("device_id", "temp-sensor-001")
BASE_TEMPERATURE = float(sensor_config.get("base_temperature", 22.0))
VARIANCE = float(sensor_config.get("variance", 0.5))
READING_INTERVAL = float(sensor_config.get("reading_interval", 2))
EXTREME_HIGH = float(sensor_config.get("extreme_high", 35.0))
EXTREME_LOW = float(sensor_config.get("extreme_low", 10.0))
DRIFT_STEP = float(sensor_config.get("drift_step", 1.5))
SERIAL_PORT = os.getenv("SERIAL_PORT") or sensor_config.get("serial_port", "/dev/ttyACM0")
BAUD_RATE = int(os.getenv("BAUD_RATE") or sensor_config.get("baud_rate", 9600))

# EMQX Cloud MQTT settings (.env takes precedence over ds_config.json)
BROKER = os.getenv("MQTT_HOST") or mqtt_config.get("broker", "")
PORT = int(os.getenv("MQTT_PORT") or mqtt_config.get("port", 8883))
TOPIC = f"iot/sensors/{DEVICE_ID}/temperature"
CONTROL_TOPIC = f"iot/sensors/{DEVICE_ID}/thermostat"

PUB_USERNAME = os.getenv("MQTT_PUBLISHER_USERNAME") or os.getenv("MQTT_USERNAME") or mqtt_config.get("username")
PUB_PASSWORD = os.getenv("MQTT_PUBLISHER_PASSWORD") or os.getenv("MQTT_PASSWORD") or mqtt_config.get("password")
SUB_USERNAME = os.getenv("MQTT_USERNAME") or PUB_USERNAME
SUB_PASSWORD = os.getenv("MQTT_PASSWORD") or PUB_PASSWORD
CA_CERT = os.getenv("MQTT_CA_CERT") or mqtt_config.get("ca_cert", "certs/emqxsl-ca.crt")

# Runtime state
pub_connected = False
sub_connected = False
thermostat_active = False
extreme_target = EXTREME_HIGH


def resolve_ca_cert(cert_value: str) -> Optional[str]:
    if not cert_value:
        return None
    p = Path(cert_value)
    if p.is_absolute() and p.is_file():
        return str(p)
    for base in (ROOT, ROOT.parent):
        candidate = base / cert_value
        if candidate.is_file():
            return str(candidate)
    return cert_value


def connect_dht11() -> Optional[Serial]:
    try:
        ser = Serial(SERIAL_PORT, BAUD_RATE, timeout=2)
        time.sleep(2)
        print(f"[INFO] Connected to DHT11 hardware on {SERIAL_PORT}")
        return ser
    except Exception as e:
        print(f"[WARN] DHT11 not available on {SERIAL_PORT} ({e}). Will use simulation fallback.")
        return None


def read_dht11_temperature(ser: Optional[Serial]) -> Optional[float]:
    if ser is None or not ser.is_open:
        return None
    try:
        ser.reset_input_buffer()
        line = ser.readline().decode("utf-8", errors="ignore").strip()
        if not line or line == "ERR":
            return None
        return round(float(line), 2)
    except (ValueError, Exception) as e:
        print(f"[WARN] DHT11 read failed ({e}). Falling back to simulated data.")
        return None


def drift_toward_target(current_temp: float, target_temp: float) -> float:
    diff = target_temp - current_temp
    if abs(diff) > DRIFT_STEP:
        step = DRIFT_STEP if diff > 0 else -DRIFT_STEP
    else:
        step = diff * 0.5
    fluctuation = random.uniform(-VARIANCE, VARIANCE)
    return round(current_temp + step + fluctuation, 2)


def parse_thermostat_command(raw_payload: str) -> Optional[bool]:
    text = raw_payload.strip()
    try:
        data = json.loads(text)
        if isinstance(data, bool):
            return data
        if isinstance(data, dict):
            for key in ("thermostat", "active", "enabled", "state", "status"):
                if key in data:
                    val = data[key]
                    if isinstance(val, bool):
                        return val
                    text = str(val).strip()
                    break
    except json.JSONDecodeError:
        pass

    lower = text.lower()
    if lower in ("on", "true", "1", "active", "enable", "enabled", "pi"):
        return True
    if lower in ("off", "false", "0", "inactive", "disable", "disabled", "sim"):
        return False
    return None


def on_pub_connect(client, userdata, flags, rc, properties=None):
    global pub_connected
    if rc == 0:
        print(f"[PUB] Connected to EMQX Broker at {BROKER}:{PORT} as {PUB_USERNAME}")
        pub_connected = True
    else:
        print(f"[PUB] Failed to connect, return code: {rc}")


def on_sub_connect(client, userdata, flags, rc, properties=None):
    global sub_connected
    if rc == 0:
        print(f"[SUB] Connected to EMQX Broker at {BROKER}:{PORT} as {SUB_USERNAME}")
        client.subscribe(CONTROL_TOPIC, qos=1)
        sub_connected = True
    else:
        print(f"[SUB] Failed to connect, return code: {rc}")


def on_subscribe(client, userdata, mid, reason_code_list, properties=None):
    codes = [str(rc) for rc in reason_code_list]
    print(f"[SUB] Subscription result for {CONTROL_TOPIC}: {', '.join(codes)}")


def on_message(client, userdata, msg):
    global thermostat_active, extreme_target
    raw = msg.payload.decode("utf-8", errors="ignore")
    new_state = parse_thermostat_command(raw)

    if new_state is None:
        print(f"[WARN] Ignored unrecognized thermostat command on {msg.topic}: {raw!r}")
        return

    if new_state != thermostat_active:
        thermostat_active = new_state
        if thermostat_active:
            print("\n>>> [THERMOSTAT ON] Switching to live DHT11 sensor stream <<<\n")
        else:
            extreme_target = EXTREME_LOW if extreme_target == EXTREME_HIGH else EXTREME_HIGH
            print(f"\n>>> [THERMOSTAT OFF] Resuming extreme mock data (target: {extreme_target}°C) <<<\n")


def configure_tls(client: mqtt.Client, ca_path: Optional[str]) -> None:
    if PORT == 8883 or os.getenv("MQTT_TLS", "").lower() == "true":
        if not ca_path or not Path(ca_path).is_file():
            print(f"[ERROR] CA certificate not found at: {ca_path}")
            sys.exit(1)
        client.tls_set(ca_certs=ca_path, cert_reqs=ssl.CERT_REQUIRED)

# from backend.ingestion.devices import registered_devices
# from backend.ingestion.year_replay import replay_year

def main():
    if not BROKER:
        print("[ERROR] MQTT_HOST is not set in .env (or ds_config.json). Exiting.")
        sys.exit(1)

    print(f"Starting Raspberry Pi sensor node for device: {DEVICE_ID}")
    print("Press Ctrl+C to stop.\n")

    ca_path = resolve_ca_cert(CA_CERT)
    ser = connect_dht11()

    # Publisher client (uses MQTT_PUBLISHER_USERNAME)
    pub_client = mqtt.Client(
        client_id=f"pi-node-pub-{DEVICE_ID}",
        callback_api_version=CallbackAPIVersion.VERSION2,
    )
    if PUB_USERNAME and PUB_PASSWORD:
        pub_client.username_pw_set(PUB_USERNAME, PUB_PASSWORD)
    configure_tls(pub_client, ca_path)
    pub_client.on_connect = on_pub_connect

    # Subscriber client (uses MQTT_USERNAME)
    sub_client = mqtt.Client(
        client_id=f"pi-node-sub-{DEVICE_ID}",
        callback_api_version=CallbackAPIVersion.VERSION2,
    )
    if SUB_USERNAME and SUB_PASSWORD:
        sub_client.username_pw_set(SUB_USERNAME, SUB_PASSWORD)
    configure_tls(sub_client, ca_path)
    sub_client.on_connect = on_sub_connect
    sub_client.on_subscribe = on_subscribe
    sub_client.on_message = on_message

    pub_client.connect(BROKER, PORT, 60)
    sub_client.connect(BROKER, PORT, 60)
    pub_client.loop_start()
    sub_client.loop_start()

    try:
        while not (pub_connected and sub_connected):
            time.sleep(0.1)

        current_temp = BASE_TEMPERATURE

        while True:
            if thermostat_active:
                if ser is None:
                    ser = connect_dht11()

                dht_temp = read_dht11_temperature(ser)
                if dht_temp is not None:
                    current_temp = dht_temp
                    source_label = "DHT11 (Hardware)"
                    data_source = "hardware"
                else:
                    current_temp = drift_toward_target(current_temp, BASE_TEMPERATURE)
                    source_label = "Simulated Fallback (Normal)"
                    data_source = "fake"
            else:
                current_temp = drift_toward_target(current_temp, extreme_target)
                source_label = f"Simulated Extreme (Target: {extreme_target}°C)"
                data_source = "fake"

            timestamp = datetime.now(timezone.utc).isoformat()

            payload = {
                "device_id": DEVICE_ID,
                "timestamp": timestamp,
                "metrics": {
                    "temperature": current_temp,
                    "units": "C",
                },
                "status": "active" if current_temp is not None else "inactive",
                "source": data_source,
                "seed_batch": "pi_living_room_node",
            }

            info = pub_client.publish(TOPIC, json.dumps(payload), qos=1)
            info.wait_for_publish(timeout=10)
            print(f"Published to {TOPIC} [{source_label}]:")
            pp(payload, indent=4)

            time.sleep(READING_INTERVAL)

    except KeyboardInterrupt:
        print("\nStopped by user.")

    finally:
        if ser is not None and ser.is_open:
            ser.close()
            print("Closed serial port.")
        sub_client.loop_stop()
        sub_client.disconnect()
        pub_client.loop_stop()
        pub_client.disconnect()
        print("Disconnected from MQTT Broker.")


if __name__ == "__main__":
    main()
