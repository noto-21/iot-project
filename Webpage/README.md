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

the default publisher repeats a four-minute basement fault cycle, with a rising bias
between seconds 6 and 76. only one fault is injected; model false positives can still
flag other sensors. fast demo cadence differs from training cadence.

the installed model is now isolation forest. alerts require its score cutoff and
at least 2 c deviation from the selected room's frozen normal baseline. the inspector
shows the baseline, deviation, raw model result, score cutoff and model version. the
house mean remains contextual information. historical alerts keep their original policy.

the basement now rises and cools by about 0.2 c per two-second reading; the first
full rise lasts 70 seconds. labels and scores never control the recovery schedule.

current live demonstration: seeded, uneven warm/recovery trends in the bedroom and
cold/recovery trends in the basement. the living room and kitchen receive no injected
faults. steps vary between 0.2, 0.4 and 0.6 c with pauses and small reversals.

## final room cycles

the current six-minute cycle uses random small steps, pauses and reversals:
kitchen about 25 c, then 19 c, then back toward 22.3 c; bedroom about 28 c
then 22 c; basement about 15 c then back toward 22.4 c. living room stays near
22.1 c without injected faults. endpoint variation is normal measurement noise.
