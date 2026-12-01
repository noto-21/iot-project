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
# Read device_id from ds_config.json, same source and default as data_source.py
DEVICE_ID="$(python3 - "$SCRIPT_DIR/data/ds_config.json" <<'EOF'
import json, sys
from pathlib import Path

p = Path(sys.argv[1])
cfg = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
print(cfg.get("sensor", {}).get("device_id", "temp-sensor-001"))
EOF
)"
TOPIC="iot/sensors/${DEVICE_ID}/thermostat"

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
