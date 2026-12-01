"""alias for the continuous publisher demo; run one publisher at a time."""

# file flow:
# forward to data_source.py --demo; run only one publisher at a time.

import sys

from data.data_source import main

if __name__ == "__main__":
    sys.argv = [sys.argv[0], "--demo"]
    main()
