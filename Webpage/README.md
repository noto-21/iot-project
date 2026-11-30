# sami's integrated dashboard

adapted from `origin/UI:Webpage/dashboard.py` at commit `1c52074`, preserving the dark
svg floor plan and room inspector. four rooms now use stored sensor readings.
local random walks, the extra bathroom and browser-only heat/cold/reset buttons
were removed. the old fakeui preview has been replaced.

install `python -m pip install -r Webpage/requirements.txt`, then run
`python -B -m Webpage.dashboard` from the repository root. the api must be running on
127.0.0.1:8060. the read token is loaded from private server settings, never browser storage.
open http://127.0.0.1:8053.

the ui displays house average, freshness, model flags and scores, recent averages,
sensor details, history with anomaly markers, and persisted alerts. reference targets
are display-only. ui callbacks read authenticated backend routes; mqtt handles ingestion.

the default publisher repeats a two-minute basement fault cycle, with a rising bias
between seconds 6 and 26. only one fault is injected; model false positives can still
flag other sensors. fast demo cadence differs from training cadence.

alerts now require both a model score above its saved threshold and at least 2 c
deviation from the current house mean, using at least two fresh peer sensors. the
raw score and raw model flag remain visible separately. this is an alert policy,
not a repair or retraining of the model. configure IOT_ANOMALY_MIN_DEVIATION_C to
change the tolerance. historical alerts retain their original policy.
