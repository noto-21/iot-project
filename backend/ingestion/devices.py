"""the four configured devices shared by publishing, ingestion and dashboard reads."""

import json
from pathlib import Path


def registered_devices():
    """load a stable registry; incoming messages cannot invent additional rooms."""
    path = Path(__file__).resolve().parents[2] / "ds_config.json"
    devices = json.loads(path.read_text())["devices"]
    return {device["device_id"]: device for device in devices}
