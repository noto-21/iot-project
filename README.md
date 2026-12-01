# iot-project

smart home temperature monitoring with mqtt, isolation forest, supabase postgres and sami's dashboard.

see [setup.md](setup.md) for installation, private settings, startup and checks.

with python 3.13 installed and `.env` configured, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_live.ps1
```

the launcher installs missing dependencies and starts the backend, dashboard and four simulated sensors in one terminal.

see [CONTRIBUTION_README.md](CONTRIBUTION_README.md) for ali's contribution and its connection to the iot course concepts.
