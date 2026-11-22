"""Dashboard API: python -m uvicorn backend.services.data_to_feature:app."""
from datetime import datetime, timezone, timedelta
from statistics import mean
from fastapi import FastAPI, HTTPException, Query
from pydantic import AwareDatetime
from backend.services.database import Database, supabase_status


def create_app(database=None):
    app = FastAPI(title='Home Temperature API', version='0.1.0',
                  description='Live readings, derived features and explicit ML availability. No demo data is generated.')
    app.state.database = database

    def store():
        if app.state.database is None:
            app.state.database = Database()
        return app.state.database

    def latest_rows():
        latest = {}
        for row in store().readings():
            latest[row['device_id']] = row
        return list(latest.values())

    def selected(device_id, start, end):
        if start and end and start > end:
            raise HTTPException(422, 'start must be at or before end')
        utc = lambda value: value.astimezone(timezone.utc).isoformat() if value else None
        return store().readings(device_id, utc(start), utc(end))

    @app.get('/health')
    def health():
        store().quality()
        return {'api': 'ok', 'storage': {'provider': 'sqlite_development', 'connected': True},
                'supabase': supabase_status(), 'model': 'not_ready'}

    @app.get('/readings/latest')
    def latest():
        return {'items': latest_rows(), 'thresholds_c': {'cold_at_or_below': 19, 'hot_at_or_above': 24.5}}

    @app.get('/readings')
    def readings(device_id: str | None = None, start: AwareDatetime | None = None,
                 end: AwareDatetime | None = None, limit: int = Query(500, ge=1, le=5000),
                 offset: int = Query(0, ge=0)):
        rows = selected(device_id, start, end)
        return {'items': rows[offset:offset + limit], 'total': len(rows), 'limit': limit, 'offset': offset}

    @app.get('/statistics')
    def statistics(device_id: str | None = None, start: AwareDatetime | None = None,
                   end: AwareDatetime | None = None):
        rows = selected(device_id, start, end)
        values = [r['temperature_c'] for r in rows]
        return {'device_id': device_id, 'count': len(values), 'average_c': mean(values) if values else None,
                'minimum_c': min(values) if values else None, 'maximum_c': max(values) if values else None,
                'aggregation': 'reading_weighted'}

    @app.get('/trends')
    def trends(window_minutes: int = Query(5, ge=1, le=1440)):
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)
        groups = {}
        for row in selected(None, cutoff, None):
            groups.setdefault(row['device_id'], []).append(row)
        items = []
        for device, rows in groups.items():
            delta = rate = None
            if len(rows) > 1:
                delta = rows[-1]['temperature_c'] - rows[-2]['temperature_c']
                seconds = (datetime.fromisoformat(rows[-1]['timestamp']) - datetime.fromisoformat(rows[-2]['timestamp'])).total_seconds()
                rate = delta * 60 / seconds if seconds else None
            items.append({'device_id': device, 'rolling_average_c': mean(r['temperature_c'] for r in rows),
                          'reading_count': len(rows), 'change_since_previous_c': delta,
                          'rate_c_per_minute': rate, 'trend': 'insufficient_data' if rate is None else
                          'warming' if rate > 0.1 else 'cooling' if rate < -0.1 else 'stable'})
        return {'window_minutes': window_minutes, 'items': items}

    @app.get('/comparisons')
    def comparisons(freshness_seconds: int = Query(30, ge=1, le=3600)):
        now = datetime.now(timezone.utc)
        rows = [r for r in latest_rows() if 0 <= (now - datetime.fromisoformat(r['timestamp'])).total_seconds() <= freshness_seconds
                and r['reported_status'] == 'active']
        items = []
        for row in rows:
            others = [r['temperature_c'] for r in rows if r['device_id'] != row['device_id']]
            baseline = mean(others) if others else None
            items.append({'device_id': row['device_id'], 'temperature_c': row['temperature_c'],
                          'other_rooms_average_c': baseline,
                          'difference_from_other_rooms_c': row['temperature_c'] - baseline if others else None})
        return {'status': 'available' if len(rows) >= 2 else 'insufficient_sensors',
                'freshness_seconds': freshness_seconds, 'house_average_c': mean(r['temperature_c'] for r in rows) if rows else None,
                'items': items}

    @app.get('/anomalies')
    def anomalies():
        return {'prediction_status': 'not_ready', 'reason': 'No trained model is installed',
                'items': [{'device_id': r['device_id'], 'timestamp': r['timestamp'],
                           'is_anomaly': None, 'anomaly_score': None} for r in latest_rows()]}

    @app.get('/alerts')
    def alerts(device_id: str | None = None, start: AwareDatetime | None = None,
               end: AwareDatetime | None = None, limit: int = Query(100, ge=1, le=1000),
               offset: int = Query(0, ge=0)):
        # Reconstruct state transitions from history so a late message does not corrupt alert state.
        events, previous = [], {}
        for row in selected(device_id, None, None):
            device, status = row['device_id'], row['temperature_status']
            old = previous.get(device, 'normal')
            if old != status:
                if old != 'normal':
                    events.append(dict(device_id=device, timestamp=row['timestamp'], type=old,
                                       event='resolved', temperature_c=row['temperature_c']))
                if status != 'normal':
                    events.append(dict(device_id=device, timestamp=row['timestamp'], type=status,
                                       event='opened', temperature_c=row['temperature_c']))
            previous[device] = status
        if start and end and start > end:
            raise HTTPException(422, 'start must be at or before end')
        events = [e for e in events if (not start or datetime.fromisoformat(e['timestamp']) >= start)
                  and (not end or datetime.fromisoformat(e['timestamp']) <= end)]
        events.reverse()
        return {'items': events[offset:offset + limit], 'total': len(events),
                'active_alert_count': sum(v != 'normal' for v in previous.values()),
                'thresholds_c': {'cold_at_or_below': 19, 'hot_at_or_above': 24.5}}

    @app.get('/sensors/status')
    def sensors(freshness_seconds: int = Query(30, ge=1, le=3600)):
        now = datetime.now(timezone.utc)
        return {'freshness_seconds': freshness_seconds, 'items': [
            {'device_id': r['device_id'], 'last_received_at': r['received_at'], 'last_reading_at': r['timestamp'],
             'seconds_since_receipt': max(0, (now - datetime.fromisoformat(r['received_at'])).total_seconds()),
             'status': 'fresh' if 0 <= (now - datetime.fromisoformat(r['timestamp'])).total_seconds() <= freshness_seconds
             and r['reported_status'] == 'active' else 'stale'} for r in latest_rows()]}

    @app.get('/quality')
    def quality():
        counts = store().quality()
        rows = store().readings()
        return {'accepted': counts.get('accepted', 0), 'rejected': counts.get('rejected', 0),
                'duplicates': counts.get('duplicate', 0),
                'converted_readings': sum(bool(r['quality_flags']) for r in rows),
                'filled_readings': 0, 'missing_readings': None,
                'missing_readings_status': 'not_implemented', 'scope': 'since_database_created'}

    return app


app = create_app()
