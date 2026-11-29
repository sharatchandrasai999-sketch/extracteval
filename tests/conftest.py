"""Make the repo root (and therefore `scripts/`) importable in tests."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
