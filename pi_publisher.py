"""
raspberry pi and arduino dht11 sensor node for temp-sensor-001 (living room).
connects to emqx cloud over tls using credentials from .env.

subscribes to iot/sensors/<device_id>/thermostat:
- "ON"  / "pi"  -> streams live arduino dht11 readings
- "OFF" / "sim" -> streams simulated extreme data to trigger dashboard alerts

uses simulated normal readings if the hardware is unavailable in live mode.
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


# load environment variables from the current directory and parent directory
ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", override=False)
load_dotenv(ROOT.parent / ".env", override=False)


# load sensor and mqtt settings from the configuration file
config_path = ROOT / "ds_config.json"
config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}

sensor_config = config.get("sensor", {})
mqtt_config = config.get("mqtt", {})


# sensor configuration with default values if settings are missing
DEVICE_ID = sensor_config.get("device_id", "temp-sensor-001")
BASE_TEMPERATURE = float(sensor_config.get("base_temperature", 22.0))
VARIANCE = float(sensor_config.get("variance", 0.5))
READING_INTERVAL = float(sensor_config.get("reading_interval", 2))

# temperature targets used to generate simulated alerts
EXTREME_HIGH = float(sensor_config.get("extreme_high", 35.0))
EXTREME_LOW = float(sensor_config.get("extreme_low", 10.0))
DRIFT_STEP = float(sensor_config.get("drift_step", 1.5))


# serial connection settings for communication with the arduino
SERIAL_PORT = os.getenv("SERIAL_PORT") or sensor_config.get("serial_port", "/dev/ttyACM0")
BAUD_RATE = int(os.getenv("BAUD_RATE") or sensor_config.get("baud_rate", 9600))


# emqx cloud connection settings, prioritizing environment variables
BROKER = os.getenv("MQTT_HOST") or mqtt_config.get("broker", "")
PORT = int(os.getenv("MQTT_PORT") or mqtt_config.get("port", 8883))

# separate mqtt topics for sending readings and receiving control commands
TOPIC = f"iot/sensors/{DEVICE_ID}/temperature"
CONTROL_TOPIC = f"iot/sensors/{DEVICE_ID}/thermostat"

# load mqtt authentication credentials
USERNAME = (
    os.getenv("MQTT_PUBLISHER_USERNAME")
    or os.getenv("MQTT_USERNAME")
    or mqtt_config.get("username")
)

PASSWORD = (
    os.getenv("MQTT_PUBLISHER_PASSWORD")
    or os.getenv("MQTT_PASSWORD")
    or mqtt_config.get("password")
)

# certificate used to verify the emqx broker during tls communication
CA_CERT = os.getenv("MQTT_CA_CERT") or mqtt_config.get("ca_cert", "certs/emqxsl-ca.crt")


# runtime state used to manage the connection and sensor mode
is_connected = False
thermostat_active = False  # starts in simulation mode
extreme_target = EXTREME_HIGH


def resolve_ca_cert(cert_value: str) -> Optional[str]:
    """locates the ca certificate using an absolute or relative path."""

    if not cert_value:
        return None

    p = Path(cert_value)

    # use the provided path if it is absolute and the certificate exists
    if p.is_absolute() and p.is_file():
        return str(p)

    # search for the certificate in the script and parent directories
    for base in (ROOT, ROOT.parent):
        candidate = base / cert_value

        if candidate.is_file():
            return str(candidate)

    return cert_value


def connect_dht11() -> Optional[Serial]:
    """opens the serial connection between the raspberry pi and arduino."""

    try:
        ser = Serial(SERIAL_PORT, BAUD_RATE, timeout=2)

        time.sleep(2)  # allow the arduino to restart after opening the connection

        print(f"[INFO] Connected to DHT11 hardware on {SERIAL_PORT}")

        return ser

    except Exception as e:

        # allow the publisher to continue without physical hardware
        print(f"[WARN] DHT11 not available on {SERIAL_PORT} ({e}). Will use simulation fallback.")

        return None


def read_dht11_temperature(ser: Optional[Serial]) -> Optional[float]:
    """reads the latest temperature sent by the arduino over usb serial."""

    # check whether the serial connection is available
    if ser is None or not ser.is_open:
        return None

    try:
        ser.reset_input_buffer()  # remove old readings from the serial buffer

        # receive and decode the temperature reading
        line = ser.readline().decode("utf-8", errors="ignore").strip()

        # ignore empty readings or sensor errors
        if not line or line == "ERR":
            return None

        return round(float(line), 2)

    except (ValueError, Exception) as e:

        # return no reading so the publisher can use simulated data
        print(f"[WARN] DHT11 read failed ({e}). Falling back to simulated data.")

        return None


def drift_toward_target(current_temp: float, target_temp: float) -> float:
    """gradually changes the simulated temperature toward the target."""

    diff = target_temp - current_temp

    # move the temperature up or down depending on the target
    if abs(diff) > DRIFT_STEP:
        step = DRIFT_STEP if diff > 0 else -DRIFT_STEP

    else:
        step = diff * 0.5  # reduce the change when approaching the target

    # add small random changes to simulate natural temperature variation
    fluctuation = random.uniform(-VARIANCE, VARIANCE)

    return round(current_temp + step + fluctuation, 2)


def parse_thermostat_command(raw_payload: str) -> Optional[bool]:
    """converts incoming thermostat commands into a boolean state."""

    text = raw_payload.strip()

    # attempt to interpret the incoming message as json
    try:
        data = json.loads(text)

        if isinstance(data, bool):
            return data

        # support different json fields used for thermostat commands
        if isinstance(data, dict):
            for key in ("thermostat", "active", "enabled", "state", "status"):
                if key in data:
                    val = data[key]

                    if isinstance(val, bool):
                        return val

                    text = str(val).strip()
                    break

    except json.JSONDecodeError:
        pass  # continue processing if the message is plain text

    # normalize the command so capitalization does not matter
    lower = text.lower()

    # enable live hardware mode
    if lower in ("on", "true", "1", "active", "enable", "enabled", "pi"):
        return True

    # enable simulated extreme temperature mode
    if lower in ("off", "false", "0", "inactive", "disable", "disabled", "sim"):
        return False

    return None  # reject unrecognized commands


def on_connect(client, userdata, flags, rc, properties=None):
    """handles the result of connecting to the mqtt broker."""

    global is_connected

    if rc == 0:
        print(f"Connected to EMQX Broker at {BROKER}:{PORT}!")

        # subscribe to the control topic to receive thermostat commands
        client.subscribe(CONTROL_TOPIC, qos=1)

        print(f"Subscribed to thermostat control topic: {CONTROL_TOPIC}")

        is_connected = True

    else:
        print(f"Failed to connect, return code: {rc}")


def on_message(client, userdata, msg):
    """processes incoming thermostat commands from the mqtt broker."""

    global thermostat_active, extreme_target

    # decode the mqtt message and determine the requested sensor mode
    raw = msg.payload.decode("utf-8", errors="ignore")
    new_state = parse_thermostat_command(raw)

    # ignore commands that do not contain a valid thermostat state
    if new_state is None:
        print(f"[WARN] Ignored unrecognized thermostat command on {msg.topic}: {raw!r}")
        return

    # only update the sensor mode if the requested state has changed
    if new_state != thermostat_active:
        thermostat_active = new_state

        if thermostat_active:

            # switch from simulated data to physical sensor readings
            print("\n>>> [THERMOSTAT ON] Switching to live DHT11 sensor stream <<<\n")

        else:

            # alternate between high and low temperature targets
            extreme_target = EXTREME_LOW if extreme_target == EXTREME_HIGH else EXTREME_HIGH

            print(f"\n>>> [THERMOSTAT OFF] Resuming extreme mock data (target: {extreme_target}°C) <<<\n")


def main():
    """manages hardware communication, mqtt connection and temperature publishing."""

    # prevent the publisher from starting without a broker address
    if not BROKER:
        print("[ERROR] MQTT_HOST is not set in .env (or ds_config.json). Exiting.")
        sys.exit(1)

    print(f"Starting Raspberry Pi sensor node for device: {DEVICE_ID}")
    print("Press Ctrl+C to stop.\n")

    # attempt to establish communication with the arduino
    ser = connect_dht11()

    # create an mqtt client with a unique identifier for the sensor
    client = mqtt.Client(
        client_id=f"pi-node-{DEVICE_ID}",
        callback_api_version=CallbackAPIVersion.VERSION2,
    )

    # configure authentication credentials for emqx
    if USERNAME and PASSWORD:
        client.username_pw_set(USERNAME, PASSWORD)

    # enable encrypted communication when tls is required
    if PORT == 8883 or os.getenv("MQTT_TLS", "").lower() == "true":

        ca_path = resolve_ca_cert(CA_CERT)

        # stop the publisher if the required certificate is unavailable
        if not ca_path or not Path(ca_path).is_file():
            print(f"[ERROR] CA certificate not found at: {ca_path}")
            sys.exit(1)

        # configure tls and require verification of the broker certificate
        client.tls_set(ca_certs=ca_path, cert_reqs=ssl.CERT_REQUIRED)

    # register callbacks for connection events and incoming messages
    client.on_connect = on_connect
    client.on_message = on_message

    # connect to emqx with a keep-alive interval of 60 seconds
    client.connect(BROKER, PORT, 60)

    # process mqtt messages in a background thread
    client.loop_start()

    print(f"Connecting to EMQX Broker at {BROKER}:{PORT}...")

    try:

        # wait until the mqtt connection is established
        while not is_connected:
            time.sleep(0.1)

        current_temp = BASE_TEMPERATURE

        # continuously collect and publish temperature readings
        while True:

            if thermostat_active:

                # retry the serial connection if the arduino was unavailable
                if ser is None:
                    ser = connect_dht11()

                dht_temp = read_dht11_temperature(ser)

                if dht_temp is not None:

                    # use the actual temperature received from the arduino
                    current_temp = dht_temp
                    source_label = "DHT11 (Hardware)"
                    data_source = "hardware"

                else:

                    # generate normal simulated readings if hardware data is unavailable
                    current_temp = drift_toward_target(current_temp, BASE_TEMPERATURE)
                    source_label = "Simulated Fallback (Normal)"
                    data_source = "fake"

            else:

                # generate extreme temperatures to test alerts and anomaly detection
                current_temp = drift_toward_target(current_temp, extreme_target)
                source_label = f"Simulated Extreme (Target: {extreme_target}°C)"
                data_source = "fake"

            # generate a timezone-aware utc timestamp for the reading
            timestamp = datetime.now(timezone.utc).isoformat()

            # structure the reading using the expected mqtt payload format
            payload = {
                "device_id": DEVICE_ID,
                "timestamp": timestamp,
                "metrics": {
                    "temperature": current_temp,
                    "units": "C",
                },
                "status": "active" if current_temp is not None else "inactive",
                "source": data_source,  # identifies hardware or simulated readings
                "seed_batch": "pi_living_room_node",
            }

            # convert the payload to json and publish with qos 1
            info = client.publish(TOPIC, json.dumps(payload), qos=1)

            # wait up to 10 seconds for the broker acknowledgement
            info.wait_for_publish(timeout=10)

            # display the published reading and its data source
            print(f"Published to {TOPIC} [{source_label}]:")
            pp(payload, indent=4)

            # control how frequently temperature readings are published
            time.sleep(READING_INTERVAL)

    except KeyboardInterrupt:

        # allow the user to stop the publisher using ctrl+c
        print("\nStopped by user.")

    finally:

        # close the serial connection to release hardware resources
        if ser is not None and ser.is_open:
            ser.close()
            print("Closed serial port.")

        # stop the mqtt background thread and disconnect from emqx
        client.loop_stop()
        client.disconnect()

        print("Disconnected from MQTT Broker.")


# start the sensor node when the file is executed directly
if __name__ == "__main__":
    main()