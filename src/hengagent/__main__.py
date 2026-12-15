"""Allow `python -m hengagent ...` when src is on PYTHONPATH."""

from .cli import main

raise SystemExit(main())
