"""Run in a second terminal: python -m backend.services.subscriber."""
import json
import logging
import os
from pathlib import Path
import paho.mqtt.client as mqtt
from backend.services.database import Database
from backend.services.ingestion import ingest


def main():
    logging.basicConfig(level=logging.INFO)
    config = json.loads((Path(__file__).resolve().parents[2] / 'ds_config.json').read_text())['mqtt']
    database = Database()
    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
    username = os.getenv('MQTT_USERNAME', config.get('username'))
    if username:
        client.username_pw_set(username, os.getenv('MQTT_PASSWORD', config.get('password')))
    port = int(os.getenv('MQTT_PORT', config.get('port', 1883)))
    if port == 8883 or os.getenv('MQTT_TLS', '').lower() == 'true':
        client.tls_set()

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.subscribe('iot/sensors/+/temperature', qos=1)
            logging.info('Connected and subscribing')
        else:
            logging.error('Connection refused: %s', reason_code)

    def on_message(client, userdata, message):
        try:
            logging.info('Ingestion: %s', ingest(database, message.payload, message.topic))
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            logging.warning('Rejected reading: %s', exc)

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(os.getenv('MQTT_HOST', config.get('broker', 'localhost')), port, 60)
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        pass
    finally:
        client.disconnect()


if __name__ == '__main__':
    main()
