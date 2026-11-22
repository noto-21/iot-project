"""Common normalization for live ingestion and future notebooks."""
from backend.services.data_validator import SensorMessage


def normalize(payload: dict, topic: str) -> dict:
    message = SensorMessage.model_validate(payload)
    if topic != f'iot/sensors/{message.device_id}/temperature':
        raise ValueError('Device ID does not match topic')
    flags = []
    if isinstance(payload['metrics']['temperature'], str):
        flags.append('numeric_string_converted')
    value = message.metrics.temperature
    if message.metrics.units == 'F':
        value = (value - 32) * (5 / 9)
        flags.append('converted_fahrenheit')
    status = 'cold' if value <= 19 else 'hot' if value >= 24.5 else 'normal'
    return dict(device_id=message.device_id, timestamp=message.timestamp.isoformat(),
                temperature_c=value, temperature_status=status,
                reported_status=message.status, quality_flags=flags, raw=payload,
                prediction_status='not_ready', is_anomaly=None, anomaly_score=None)
