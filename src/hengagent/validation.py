"""Walk-forward validation with an embargo.

Every test timestamp is strictly after its training window, and an embargo
gap removes bars whose targets would otherwise overlap the test period.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .models import FeatureRow


@dataclass
class Split:
    train: list[int]
    test: list[int]
    test_ts: datetime


def walk_forward(
    rows: list[FeatureRow],
    *,
    min_train: int = 40,
    embargo_bars: int = 1,
    bar_minutes: int = 60,
) -> list[Split]:
    labeled = [index for index, row in enumerate(rows) if row.target_ret is not None]
    if not labeled:
        return []
    stamps = sorted({rows[index].ts for index in labeled})
    gap = timedelta(minutes=bar_minutes * max(0, embargo_bars))
    splits: list[Split] = []
    for stamp in stamps:
        train = [index for index in labeled if rows[index].ts <= stamp - gap]
        if len(train) < min_train:
            continue
        test = [index for index in labeled if rows[index].ts == stamp]
        if not test:
            continue
        splits.append(Split(train=train, test=test, test_ts=stamp))
    return splits
