#!/bin/bash

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ -f "$SCRIPT_DIR/.env" ]; then
    ENV_DIR="$SCRIPT_DIR"
elif [ -f "$SCRIPT_DIR/../.env" ]; then
    ENV_DIR="$SCRIPT_DIR/.."
else
    echo "[ERROR] .env file not found."
    exit 1
fi

set -a
source "$ENV_DIR/.env"
set +a

PORT="${MQTT_PORT:-8883}"
USER="${MQTT_PUBLISHER_USERNAME:-$MQTT_USERNAME}"
PASS="${MQTT_PUBLISHER_PASSWORD:-$MQTT_PASSWORD}"
CERT_REL="${MQTT_CA_CERT:-certs/emqxsl-ca.crt}"
CA_PATH=$([[ "$CERT_REL" = /* ]] && echo "$CERT_REL" || echo "$ENV_DIR/$CERT_REL")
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

mosquitto_pub -h "$MQTT_HOST" -p "$PORT" --cafile "$CA_PATH" \
    -u "$USER" -P "$PASS" -t "$TOPIC" -m "$PAYLOAD" -q 1 \
    && echo "Thermostat set to $PAYLOAD on $TOPIC"
