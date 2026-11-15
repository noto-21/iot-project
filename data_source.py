"""
TODO:
Use MQTT protocol to publish the data to a broker instead of printing it to the console.
"""

import time
import random
import json
import paho.mqtt.client as mqtt  # Fully implement later
from datetime import datetime, timezone


# Config
DEVICE_ID = "temp-sensor-001"
BASE_TEMPERATURE = 22.0  # Base temperature in Celsius
VARIANCE = 0.5  # Maximum variance in temperature readings
READING_INTERVAL = 2  # Interval between readings in seconds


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


def main():
    print(f"starting IoT simulation for device: {DEVICE_ID}")
    print("Press Ctrl+C to stop the simulation.\n")
    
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
                "status": "inactive"
            }
            
            # Output data for transmission
            json_payload = json.dumps(payload)
            print(f"Published: {json_payload}")
            
            # Wait for next reading cycle
            time.sleep(READING_INTERVAL)
    
    except KeyboardInterrupt:
        print("\nSimulation stopped by user.")


if __name__ == "__main__":
    main()
