"""alias for the continuous publisher demo; run one publisher at a time."""

import sys

from data_source import main

if __name__ == "__main__":
    sys.argv = [sys.argv[0], "--demo"]
    main()
