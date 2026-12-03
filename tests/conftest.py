"""Pytest configuration ensuring backend package is importable and PAPER mode is forced."""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ["DEFAULT_EXECUTION_MODE"] = "PAPER"
os.environ["AUTO_DOWNLOAD_SCRIP_MASTER"] = "false"
