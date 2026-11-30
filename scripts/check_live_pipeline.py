"""observe the current publisher and verify live inference, alerts and recovery.

run: python -B -m scripts.check_live_pipeline
validation, duplicate handling and role restrictions have separate unit/security tests.
"""

# file flow:
# forward the familiar acceptance-check command to check_isolation_live; this is a shortcut,
# not a second pipeline.

from scripts.check_isolation_live import main

if __name__ == "__main__":
    main()
