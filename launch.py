"""The earlier way to start ScopeSense. It starts the same app as bench.py."""

import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).with_name("bench.py")), run_name="__main__")
