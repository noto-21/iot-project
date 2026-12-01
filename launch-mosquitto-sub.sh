#!/bin/bash

# Start the Mosquitto MQTT broker if it isn't already running
if ! systemctl is-active --quiet mosquitto; then
    echo "Starting Mosquitto MQTT broker..."
    sudo systemctl start mosquitto
    sleep 1
else
    echo "Mosquitto MQTT broker is already running."
fi

# Start mosquitto_sub in the background to monitor both temperature & thermostat topics
#    (-v prints the topic name alongside each message)
mosquitto_sub -h localhost -t "iot/sensors/#" -u "iot_project" -P "iot2026" -v &
SUB_PID=$!

# Cleanly stop the background subscriber when the script exits or on Ctrl+C
trap 'echo ""; echo "Stopping mosquitto_sub..."; kill "$SUB_PID" 2>/dev/null; wait "$SUB_PID" 2>/dev/null' EXIT INT TERM

# Run the main Python sensor script
echo "Starting data_source.py..."
python3 data_source.py
