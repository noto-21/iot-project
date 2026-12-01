"""
This script simulates an IoT temperature sensor device with a thermostat override.
- Thermostat OFF: Generates mock data that drifts toward extreme high/low temperatures.
- Thermostat ON: Streams live readings from an Arduino + DHT11 over USB Serial,
  gracefully falling back to normal simulated readings if the hardware is unavailable.
"""

import time
import random
import json
from datetime import datetime, timezone
from pprint import pprint as pp
from typing import Optional
import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

try:
    from serial import Serial
except ImportError:
    serial = None


# Config
with open(
    file="ds_config.json",
    mode="r",
    encoding="utf-8"
) as config_file:
    config = json.load(config_file)

sensor_config = config.get("sensor", {})
mqtt_config = config.get("mqtt", {})

DEVICE_ID = sensor_config.get("device_id", "temp-sensor-001")
BASE_TEMPERATURE = sensor_config.get("base_temperature", 22.0)
VARIANCE = sensor_config.get("variance", 0.5)
READING_INTERVAL = sensor_config.get("reading_interval", 2)
EXTREME_HIGH = sensor_config.get("extreme_high", 35.0)
EXTREME_LOW = sensor_config.get("extreme_low", 10.0)
DRIFT_STEP = sensor_config.get("drift_step", 1.5)
SERIAL_PORT = sensor_config.get("serial_port", "/dev/ttyACM0")
BAUD_RATE = sensor_config.get("baud_rate", 9600)

# MQTT
BROKER = mqtt_config.get("broker", "localhost")
PORT = mqtt_config.get("port", 1883)
TOPIC = f"iot/sensors/{DEVICE_ID}/temperature"
CONTROL_TOPIC = f"iot/sensors/{DEVICE_ID}/thermostat"
USERNAME = mqtt_config.get("username", None)
PASSWORD = mqtt_config.get("password", None)

# Runtime state
is_connected = False
thermostat_active = False
extreme_target = EXTREME_HIGH  # Alternates between EXTREME_HIGH and EXTREME_LOW


def connect_dht11() -> Optional["Serial"]:
    """Attempts to open the Arduino USB serial connection. Returns None if unavailable."""
    if Serial is None:
        print("[WARN] pyserial not installed. Hardware DHT11 disabled; using simulation fallback.")
        return None
    try:
        ser = Serial(SERIAL_PORT, BAUD_RATE, timeout=2)
        time.sleep(2)  # Allow Arduino auto-reset
        print(f"[INFO] Connected to DHT11 hardware on {SERIAL_PORT}")
        return ser
    except Exception as e:
        print(f"[WARN] DHT11 not available on {SERIAL_PORT} ({e}). Will use simulation fallback.")
        return None


def read_dht11_temperature(ser: Optional["Serial"]) -> Optional[float]:
    """Reads a fresh temperature reading from the Arduino over USB Serial."""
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
    """Moves current_temp smoothly toward target_temp with realistic variance."""
    diff = target_temp - current_temp
    if abs(diff) > DRIFT_STEP:
        step = DRIFT_STEP if diff > 0 else -DRIFT_STEP
    else:
        step = diff * 0.5  # Settle gently once near the target

    fluctuation = random.uniform(-VARIANCE, VARIANCE)
    return round(current_temp + step + fluctuation, 2)


def parse_thermostat_command(raw_payload: str) -> Optional[bool]:
    """
    Accepts flexible dashboard payloads:
    - Plain text: "ON", "OFF", "true", "false", "1", "0"
    - JSON: {"thermostat": true}, {"state": "ON"}, {"active": false}
    """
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
    if lower in ("on", "true", "1", "active", "enable", "enabled"):
        return True
    if lower in ("off", "false", "0", "inactive", "disable", "disabled"):
        return False
    return None


def on_connect(client, userdata, flags, rc, properties):
    global is_connected
    if rc == 0:
        print(f"Connected to MQTT Broker at {BROKER}!")
        client.subscribe(CONTROL_TOPIC)
        print(f"Subscribed to thermostat control topic: {CONTROL_TOPIC}")
        is_connected = True
    else:
        print(f"Failed to connect, return code {rc}")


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
            # Flip between high and low extremes for the next demo cycle
            extreme_target = EXTREME_LOW if extreme_target == EXTREME_HIGH else EXTREME_HIGH
            print(f"\n>>> [THERMOSTAT OFF] Resuming extreme mock data (target: {extreme_target}°C) <<<\n")


def main():
    print(f"Starting IoT sensor node for device: {DEVICE_ID}")
    print("Press Ctrl+C to stop.\n")

    ser = connect_dht11()

    # Initialize MQTT client
    client = mqtt.Client(callback_api_version=CallbackAPIVersion.VERSION2)
    if USERNAME and PASSWORD:
        client.username_pw_set(USERNAME, PASSWORD)

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(BROKER, PORT, 60)
    client.loop_start()

    if not is_connected:
        print("Connecting to MQTT Broker...")
        while not is_connected:
            time.sleep(0.1)

    current_temp = BASE_TEMPERATURE

    try:
        while True:
            if thermostat_active:
                # Re-attempt hardware connection if Arduino was plugged in mid-run
                if ser is None and Serial is not None:
                    ser = connect_dht11()

                dht_temp = read_dht11_temperature(ser)
                if dht_temp is not None:
                    current_temp = dht_temp
                    source_label = "DHT11 (Hardware)"
                else:
                    # Graceful fallback: normalize toward base_temperature
                    current_temp = drift_toward_target(current_temp, BASE_TEMPERATURE)
                    source_label = "Simulated Fallback (Normal)"
            else:
                # Thermostat OFF: drift toward extreme high/low to trigger dashboard alert
                current_temp = drift_toward_target(current_temp, extreme_target)
                source_label = f"Simulated Extreme (Target: {extreme_target}°C)"

            timestamp = datetime.now(timezone.utc).isoformat()

            payload = {
                "device_id": DEVICE_ID,
                "timestamp": timestamp,
                "metrics": {
                    "temperature": current_temp,
                    "units": "C"
                },
                "status": "inactive" if current_temp is None
                    or timestamp is None
                    or DEVICE_ID is None
                    else "active"
            }

            client.publish(TOPIC, json.dumps(payload))
            print(f"Published to {TOPIC} [{source_label}]:")
            pp(payload, indent=4)

            time.sleep(READING_INTERVAL)

    except KeyboardInterrupt:
        print("\nStopped by user.")

    finally:
        if ser is not None and ser.is_open:
            ser.close()
            print("Closed serial port.")
        client.loop_stop()
        client.disconnect()
        print("Disconnected from MQTT Broker.")


if __name__ == "__main__":
    main()
