# source file map

code lines exclude blank lines, comments and python docstrings. powershell counts nonblank, noncomment lines. notebooks, datasets, artifacts, sql and styles are excluded from these source totals.

.py: 63 files, 7,539 total lines, 5,866 code lines.

.ps1: 4 files, 83 total lines, 56 code lines.

four shortcut wrappers can be consolidated: `scripts/check_live_pipeline.py`, `scripts/simulate_faults.py`, `scripts/run_fault_demo.ps1`, and `scripts/start_fault_demo.ps1`. they remain available for existing commands. tests, training tools and package initializers serve separate purposes.

| file | total lines | code lines |
| --- | ---: | ---: |
| `Webpage/__init__.py` | 5 | 0 |
| `Webpage/dashboard.py` | 338 | 284 |
| `Webpage/data_client.py` | 122 | 98 |
| `backend/__init__.py` | 5 | 0 |
| `backend/api/__init__.py` | 5 | 0 |
| `backend/api/auth.py` | 134 | 56 |
| `backend/api/dashboard_batch.py` | 114 | 86 |
| `backend/api/dashboard_stream.py` | 235 | 189 |
| `backend/api/routes.py` | 75 | 44 |
| `backend/api/setup_demo_access.py` | 46 | 32 |
| `backend/database/__init__.py` | 5 | 0 |
| `backend/database/connection.py` | 233 | 186 |
| `backend/database/database_read.py` | 229 | 181 |
| `backend/database/database_write.py` | 150 | 114 |
| `backend/database/table_models.py` | 108 | 45 |
| `backend/ingestion/__init__.py` | 5 | 0 |
| `backend/ingestion/demo_source.py` | 150 | 109 |
| `backend/ingestion/devices.py` | 15 | 6 |
| `backend/ingestion/standardizer.py` | 190 | 112 |
| `backend/ingestion/subscriber.py` | 374 | 238 |
| `backend/ingestion/validation.py` | 130 | 70 |
| `backend/ingestion/year_replay.py` | 139 | 121 |
| `backend/ml/__init__.py` | 5 | 0 |
| `backend/ml/feature_engineering.py` | 59 | 48 |
| `backend/ml/inference.py` | 193 | 141 |
| `backend/ml/live_baseline.py` | 176 | 129 |
| `backend/ml/model_maintenance.py` | 41 | 29 |
| `backend/ml/model_test.py` | 23 | 13 |
| `backend/ml/room_cycles.py` | 164 | 123 |
| `backend/processing/__init__.py` | 5 | 0 |
| `backend/processing/batch.py` | 173 | 135 |
| `backend/tests/__init__.py` | 5 | 0 |
| `backend/tests/authorization_test.py` | 149 | 126 |
| `backend/tests/batch_test.py` | 89 | 76 |
| `backend/tests/connection_test.py` | 109 | 90 |
| `backend/tests/dashboard_ui_test.py` | 153 | 134 |
| `backend/tests/demo_routes.py` | 98 | 65 |
| `backend/tests/devices_test.py` | 39 | 30 |
| `backend/tests/env_test.py` | 60 | 47 |
| `backend/tests/fake_repository.py` | 66 | 51 |
| `backend/tests/integration_test.py` | 208 | 179 |
| `backend/tests/live_baseline_test.py` | 123 | 108 |
| `backend/tests/live_inference_test.py` | 133 | 116 |
| `backend/tests/room_cycles_test.py` | 61 | 48 |
| `backend/tests/routes_test.py` | 220 | 195 |
| `backend/tests/security_test.py` | 100 | 81 |
| `backend/tests/sqlite_repository.py` | 94 | 71 |
| `backend/tests/subscriber_test.py` | 47 | 35 |
| `backend/tests/support.py` | 11 | 4 |
| `backend/tests/validation_test.py` | 117 | 101 |
| `backend/tests/year_replay_test.py` | 145 | 126 |
| `data_source.py` | 166 | 133 |
| `scripts/check_isolation_live.py` | 133 | 116 |
| `scripts/check_live_pipeline.py` | 14 | 3 |
| `scripts/check_room_isolation.py` | 139 | 122 |
| `scripts/evaluate_realistic_rooms.py` | 199 | 178 |
| `scripts/generate_intel_year.py` | 335 | 306 |
| `scripts/generate_room_cycles.py` | 97 | 80 |
| `scripts/run_fault_demo.ps1` | 8 | 4 |
| `scripts/run_live.ps1` | 43 | 33 |
| `scripts/setup_database_security.py` | 105 | 84 |
| `scripts/simulate_faults.py` | 12 | 5 |
| `scripts/simulate_test.py` | 238 | 195 |
| `scripts/start_fault_demo.ps1` | 6 | 2 |
| `scripts/start_live.ps1` | 26 | 17 |
| `scripts/test_live.py` | 112 | 93 |
| `scripts/train_room_isolation.py` | 316 | 279 |
