#!/bin/bash

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 1. Load .env from script directory or parent directory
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
CERT_REL="${MQTT_CA_CERT:-certs/emqxsl-ca.crt}"
CA_PATH=$([[ "$CERT_REL" = /* ]] && echo "$CERT_REL" || echo "$ENV_DIR/$CERT_REL")

# 2. Optional: Monitor all sensor traffic in the background via EMQX Cloud
#    (Note: data_source.py already prints its own published/received messages)
mosquitto_sub -h "$MQTT_HOST" -p "$PORT" --cafile "$CA_PATH" \
    -u "$MQTT_USERNAME" -P "$MQTT_PASSWORD" \
    -t "iot/sensors/#" -v &
SUB_PID=$!

trap 'echo ""; echo "Stopping mosquitto_sub..."; kill "$SUB_PID" 2>/dev/null; wait "$SUB_PID" 2>/dev/null' EXIT INT TERM

# 3. Run data_source.py using the venv if it exists
PYTHON_BIN="$SCRIPT_DIR/venv/bin/python3"
[ -x "$PYTHON_BIN" ] || PYTHON_BIN="python3"

echo "Starting the pi hardware publisher against EMQX ($MQTT_HOST:$PORT)..."
"$PYTHON_BIN" "$SCRIPT_DIR/data/data_source.py"
