"""observe the current publisher and verify live inference, alerts and recovery.

run: python -B -m scripts.check_live_pipeline
validation, duplicate handling and role restrictions have separate unit/security tests.
"""

from scripts.check_isolation_live import main

if __name__ == "__main__":
    main()
