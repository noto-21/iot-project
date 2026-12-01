"""offline temporal features matching the executed intel benchmark.

shared with the separate simulated acceptance test. this does not enable live inference.
all peer joins look backward; labels and scenario metadata are never predictors.
"""

# file flow:
# build past-only features for the earlier benchmark models and their regression checks.

import numpy as np
import pandas as pd


def temporal_features(device, own, all_devices):
    value = own.temperature_c
    result = own.copy()
    elapsed = own.index.to_series().diff().dt.total_seconds()
    previous = elapsed.le(300) & elapsed.gt(0)
    result["change_since_previous_c"] = value.diff().where(previous)
    result["seconds_since_previous"] = elapsed.where(previous)
    result["rate_c_per_minute"] = (
        result.change_since_previous_c * 60 / result.seconds_since_previous
    )
    rolling = value.rolling("5min", closed="both", min_periods=1)
    result["rolling_average_c"] = rolling.mean()
    result["deviation_from_average_c"] = value - result.rolling_average_c
    result["rolling_std_5min_c"] = rolling.std(ddof=0)
    result["rolling_range_5min_c"] = rolling.max() - rolling.min()
    changed = value.diff().abs().gt(0.05) | ~previous
    last_change = own.index.to_series().where(changed).ffill()
    result["unchanged_seconds"] = (
        (own.index.to_series() - last_change).dt.total_seconds().clip(0, 300)
    )
    peers = []
    left = pd.DataFrame({"timestamp": own.index})
    for other, frame in all_devices.items():
        if other == device:
            continue
        peer = pd.merge_asof(
            left,
            frame[["temperature_c"]].reset_index(),
            on="timestamp",
            direction="backward",
            tolerance=pd.Timedelta(seconds=30),
        ).temperature_c
        peers.append(peer.to_numpy())
    peer_values = (
        pd.DataFrame(np.asarray(peers).T, index=own.index)
        if peers
        else pd.DataFrame(index=own.index)
    )
    result["other_rooms_average_c"] = peer_values.mean(axis=1)
    result["other_rooms_count"] = peer_values.notna().sum(axis=1)
    result["difference_from_other_rooms_c"] = value - result.other_rooms_average_c
    result["hour_sin"] = np.sin(2 * np.pi * own.index.hour / 24)
    result["hour_cos"] = np.cos(2 * np.pi * own.index.hour / 24)
    result["weekday_sin"] = np.sin(2 * np.pi * own.index.dayofweek / 7)
    result["weekday_cos"] = np.cos(2 * np.pi * own.index.dayofweek / 7)
    return result.replace([np.inf, -np.inf], np.nan)
