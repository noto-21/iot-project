"""
This script simulates an IoT temperature sensor device.
It generates temperature readings and publishes them to an MQTT broker.
"""

import time
import random
import json
from datetime import datetime, timezone
from pprint import pp
import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion


# Config
with open(
    file="ds_config.json",
    mode="r",
    encoding="utf-8"
) as config_file:
    config = json.load(config_file)

# Get configs
sensor_config = config.get("sensor", {})
mqtt_config = config.get("mqtt", {})

DEVICE_ID = sensor_config.get("device_id", "temp-sensor-001")
BASE_TEMPERATURE = sensor_config.get("base_temperature", 22.0)
VARIANCE = sensor_config.get("variance", 0.5)
READING_INTERVAL = sensor_config.get("reading_interval", 2)

# MQTT
BROKER = mqtt_config.get("broker", "localhost")
PORT = mqtt_config.get("port", 1883)
TOPIC = f"iot/sensors/{DEVICE_ID}/temperature"
USERNAME = mqtt_config.get("username", None)
PASSWORD = mqtt_config.get("password", None)


is_connected = False


def generate_temperature(current_temp: float) -> float:
    """
    Simulates realistic temperature fluctuation

    Args:
        current_temp (float): The current temperature reading

    Returns:
        float: A simulated temperature reading
    """
    
    fluctuation = random.uniform(-VARIANCE, VARIANCE)
    new_temp = current_temp + fluctuation
    
    return round(new_temp, 2)


def on_connect(client, userdata, flags, rc, properties):
    """
    Callback for when client connects to broker.
    Updated for Paho MQTT v2.0 to include properties parameter.

    Args:
        client: The MQTT client instance
        userdata: The private user data
        flags: Response flags sent by the broker
        rc: The connection result
        properties: MQTT v5.0 properties
    """
    global is_connected
    
    if rc == 0:
        print(f"Connected to MQTT Broker at {BROKER}!")
        is_connected = True
    else:
        print(f"Failed to connect, return code {rc}")


def main():
    """
    Generate sensor data and publish using MQTT
    """
    print(f"Starting IoT simulation for device: {DEVICE_ID}")
    print("Press Ctrl+C to stop the simulation.\n")
    
    # Initialize MQTT client
    client = mqtt.Client(callback_api_version=CallbackAPIVersion.VERSION2)
    
    if USERNAME and PASSWORD:
        client.username_pw_set(USERNAME, PASSWORD)
    
    client.on_connect = on_connect

    client.connect(BROKER, PORT, 60)
    client.loop_start()  # Start the MQTT client loop in a separate thread
    
    if not is_connected:
        print("Connecting to MQTT Broker...")
        while not is_connected:
            time.sleep(0.1)  # Wait for connection to establish
    
    current_temp = BASE_TEMPERATURE
    
    try:
        while True:
            # Generate new data
            current_temp = generate_temperature(current_temp)
            timestamp = datetime.now(timezone.utc).isoformat()
            
            # Format as JSON payload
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
            
            # Output data for transmission
            json_payload = json.dumps(payload)
            
            client.publish(TOPIC, json_payload)
            print(f"Published to {TOPIC}:")
            pp(payload, indent=4)
            
            # Wait for next reading cycle
            time.sleep(READING_INTERVAL)
    
    except KeyboardInterrupt:
        print("\nSimulation stopped by user.")
    
    finally:
        client.loop_stop()  # Stop the MQTT client loop
        client.disconnect()  # Disconnect from the broker
        print("Disconnected from MQTT Broker.")


if __name__ == "__main__":
    main()
