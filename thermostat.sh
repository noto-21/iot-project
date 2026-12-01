#!/bin/bash

HOST="localhost"
PORT="1883"
USER="iot_project"
PASS="iot2026"
TOPIC="iot/sensors/temp-sensor-001/thermostat"

case "${1,,}" in
    on)
        PAYLOAD="ON"
        ;;
    off)
        PAYLOAD="OFF"
        ;;
    *)
        echo "Usage: $0 {on|off}"
        exit 1
        ;;
esac

mosquitto_pub -h "$HOST" -p "$PORT" -u "$USER" -P "$PASS" -t "$TOPIC" -m "$PAYLOAD" \
    && echo "Thermostat set to $PAYLOAD on $TOPIC"
