#!/usr/bin/env python3
"""Run the CWT HengSeng sentiment agent without installing the package.

    python run.py demo
    python run.py run
    python run.py doctor
    python run.py selftest
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from hengagent.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
