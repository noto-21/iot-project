# live pipeline verification — november 29, 2026

## current sami ui integration

the preview was replaced with sami's Dash floor plan from UI commit 1c52074.
production fake read/write routes were moved into isolated authentication tests.
the ui now displays stored readings, house average, sensor information, history,
model flags and scores, and linked alerts. it polls every two seconds.

the first integrated basement demo was flagged at source elapsed 8.0 seconds:
23.17 c, score 0.9648387432098389, with a linked persisted anomaly alert.
normal-room simulated noise was subsequently reduced after sustained-stream checks
showed false positives. no model threshold was changed to force a result.

installed the frozen synthetic-year xgboost model as synthetic-year-xgboost-v1.
its validation-selected threshold is 0.8291969299316406. no retraining occurred.
training and live inference reuse the same causal temporal feature helper.

## completed checks

- local suite: 72 tests, 55 passed and 17 optional tests skipped.
- six live postgres permission tests passed using restricted logins.
- cloud mqtt tls and qos 1 publishing, subscriber validation, standardization,
  model inference, supabase persistence, authenticated api, and four-room ui passed.
- marked acceptance run: fake-live-check-834dcfb1. a 31 c sensor spike scored
  0.9999736547470093 and created a linked anomaly alert.
- duplicate publication produced one reading; malformed json was rejected.
- invalid api token returned 401; write-only api identity could not read (403).
- daily summary for 2026-11-28 was calculated and persisted.
- browser displayed model: scored, per-device scores, and saved anomaly alerts.
- latest/recent dashboard queries now bound results in postgres.

## commands

start four visible terminals from the project root:

```powershell
powershell.exe -File scripts/start_live.ps1
```

run the explicit cloud acceptance check (writes marked synthetic test readings):

```powershell
python -B -m scripts.check_live_pipeline
```

run isolated tests with live inference disabled except in explicit model tests:

```powershell
$env:IOT_MODEL_ENABLED='false'
python -B -m unittest discover -s backend/tests -p '*_test.py' -q
```

## limits

this verifies integration, not real-home detection accuracy. the artifact was trained
on simulated faults, and subtle faults can still be missed. monthly retraining is
not automated. the 17 skipped tests need their optional isolated postgres/mqtt setup.
test records remain marked in raw_payload.seed_batch. old seeded history is retained.

## house-average alert policy

raw model flags remain separate from alerts. house-average-v1 requires a high model
score plus at least 2 c deviation from the mean of the current sensor and fresh peers
(at least two peers). tests cover near-average false positives, low scores, missing
baselines and a single drifting sensor. this does not improve raw model accuracy.

final live policy check: basement first qualified at source elapsed 14.0 seconds,
25.19 c against house mean 22.9525 c (deviation 2.2375 c), score 0.9938148260.
all three normal rooms had no current alert in the subsequent live check.
local verification: 82 tests, 65 passed and 17 optional tests skipped; six live
database permission checks passed. raw model reliability still needs a better-matched
labelled dataset and independent evaluation; the alert policy is a separate safeguard.
