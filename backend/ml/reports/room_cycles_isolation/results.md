# labelled room-cycle isolation forest

365 days, 63,072,000 readings, 2-second sampling, four rooms.

| evaluation | precision | recall | f1 | false positives | missed anomalies |
|---|---:|---:|---:|---:|---:|
| raw isolation forest | 0.8389 | 1.0000 | 0.9124 | 7,581 | 0 |
| model plus baseline gate | 0.9949 | 0.9947 | 0.9948 | 200 | 209 |
| baseline rule | 0.9949 | 0.9947 | 0.9948 | 200 | 209 |

raw roc auc: 0.9995; average precision: 0.8389.

events detected: 449/449; median delay: 0.0 seconds.

synthetic-data evaluation only. the evaluated artifact is now installed as room-cycles-isolation-forest-v1; see live_verification.json for the actual mqtt check.
