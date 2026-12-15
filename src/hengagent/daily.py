"""Next-trading-day close prediction, evaluated out of sample.

The brief can be read as "n+1 = next bar" or "n+1 = next session". The bar-level
model in `model.py` covers the first reading; this module covers the second.

Definition used here: for each asset and each local trading date D, the features
are those of the last bar of D (all known at that close) and the target is the
return from the close of D to the close of the next local trading date with
bars. Training for test date D only uses rows from dates strictly before D.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from .models import Asset, Bar, FeatureRow
from .model import Logistic, Ridge, mae, spearman
from .validation import Split  # noqa: F401  (import kept for type parity)

EXCHANGE_TZ = {
    "HKEX": timezone(timedelta(hours=8)),
    "KRX": timezone(timedelta(hours=9)),
}


@dataclass
class DailyRow:
    symbol: str
    exchange: str
    day: date
    ts: datetime
    close: float
    x: list[float]
    features: dict[str, float]
    target_ret: float | None = None


def _local_day(stamp: datetime, exchange: str) -> date:
    return stamp.astimezone(EXCHANGE_TZ.get(exchange, timezone.utc)).date()


def build_daily_rows(
    assets: list[Asset],
    bars: list[Bar],
    rows: list[FeatureRow],
) -> list[DailyRow]:
    """One row per asset per local trading date, features from the last bar."""
    exchange_of = {asset.symbol: asset.exchange for asset in assets}
    last_row: dict[tuple[str, date], FeatureRow] = {}
    for row in rows:
        exchange = exchange_of.get(row.symbol)
        if exchange is None:
            continue
        day = _local_day(row.ts, exchange)
        current = last_row.get((row.symbol, day))
        if current is None or row.ts > current.ts:
            last_row[(row.symbol, day)] = row

    by_symbol: dict[str, list[DailyRow]] = {}
    for (symbol, day), row in last_row.items():
        exchange = exchange_of[symbol]
        by_symbol.setdefault(symbol, []).append(
            DailyRow(
                symbol=symbol,
                exchange=exchange,
                day=day,
                ts=row.ts,
                close=row.close,
                x=list(row.x),
                features=dict(row.features),
            )
        )

    daily: list[DailyRow] = []
    for symbol, series in by_symbol.items():
        series.sort(key=lambda item: item.day)
        for index, item in enumerate(series):
            if index + 1 < len(series):
                following = series[index + 1]
                if following.close:
                    item.target_ret = following.close / item.close - 1.0
            daily.append(item)

    daily.sort(key=lambda item: (item.day, item.symbol))
    return daily


def _summarise(
    truth: list[int],
    predicted: list[int],
    truth_ret: list[float],
    predicted_ret: list[float] | None,
) -> dict:
    if not truth:
        return {"n": 0, "accuracy": 0.0, "mae": None, "ic": None}
    hits = sum(1 for a, b in zip(truth, predicted) if a == b)
    return {
        "n": len(truth),
        "accuracy": round(hits / len(truth), 4),
        "mae": round(mae(truth_ret, predicted_ret), 6) if predicted_ret is not None else None,
        "ic": round(spearman(predicted_ret, truth_ret), 4) if predicted_ret is not None else None,
    }


def evaluate_daily(
    daily: list[DailyRow],
    *,
    lam: float = 2.0,
    min_train: int = 40,
) -> dict:
    """Walk-forward by calendar date: train on earlier dates, predict each date."""
    labelled = [row for row in daily if row.target_ret is not None]
    days = sorted({row.day for row in labelled})
    predictions: list[dict] = []

    for day in days:
        train = [row for row in labelled if row.day < day]
        test = [row for row in labelled if row.day == day]
        if len(train) < min_train or not test:
            continue
        X_train = [row.x for row in train]
        y_ret = [float(row.target_ret) for row in train]
        y_dir = [1 if row.target_ret > 0 else 0 for row in train]
        ridge = Ridge(lam=lam).fit(X_train, y_ret)
        logistic = Logistic().fit(X_train, y_dir)
        majority = 1 if (sum(y_dir) / len(y_dir)) >= 0.5 else 0
        predicted = ridge.predict([row.x for row in test])
        probabilities = logistic.predict_proba([row.x for row in test])
        for row, ret, probability in zip(test, predicted, probabilities):
            predictions.append(
                {
                    "symbol": row.symbol,
                    "exchange": row.exchange,
                    "day": row.day.isoformat(),
                    "ts": row.ts,
                    "close": row.close,
                    "y_ret": float(row.target_ret),
                    "y_dir": 1 if row.target_ret > 0 else 0,
                    "pred_ret": float(ret),
                    "pred_dir": 1 if ret > 0 else 0,
                    "prob": float(probability),
                    "logistic_dir": 1 if probability >= 0.5 else 0,
                    "majority_dir": majority,
                }
            )

    if not predictions:
        return {"n": 0, "methods": {}, "per_asset": [], "per_exchange": [], "predictions": []}

    truth_dir = [row["y_dir"] for row in predictions]
    truth_ret = [row["y_ret"] for row in predictions]
    methods = {
        "ridge": _summarise(truth_dir, [row["pred_dir"] for row in predictions], truth_ret, [row["pred_ret"] for row in predictions]),
        "logistic": _summarise(truth_dir, [row["logistic_dir"] for row in predictions], truth_ret, [row["pred_ret"] for row in predictions]),
        "majority": _summarise(truth_dir, [row["majority_dir"] for row in predictions], truth_ret, None),
        "always_long": _summarise(truth_dir, [1] * len(predictions), truth_ret, None),
    }

    per_asset = []
    for symbol in sorted({row["symbol"] for row in predictions}):
        subset = [row for row in predictions if row["symbol"] == symbol]
        summary = _summarise(
            [row["y_dir"] for row in subset],
            [row["pred_dir"] for row in subset],
            [row["y_ret"] for row in subset],
            [row["pred_ret"] for row in subset],
        )
        per_asset.append({"symbol": symbol, **summary})

    per_exchange = []
    for exchange in sorted({row["exchange"] for row in predictions}):
        subset = [row for row in predictions if row["exchange"] == exchange]
        summary = _summarise(
            [row["y_dir"] for row in subset],
            [row["pred_dir"] for row in subset],
            [row["y_ret"] for row in subset],
            [row["pred_ret"] for row in subset],
        )
        per_exchange.append({"exchange": exchange, **summary})

    return {
        "n": len(predictions),
        "methods": methods,
        "per_asset": per_asset,
        "per_exchange": per_exchange,
        "predictions": predictions,
    }


def latest_daily_predictions(daily: list[DailyRow], *, lam: float = 2.0) -> list[dict]:
    """Fit on every labelled daily row and predict the most recent date per asset."""
    labelled = [row for row in daily if row.target_ret is not None]
    if len(labelled) < 10:
        return []
    X = [row.x for row in labelled]
    y_ret = [float(row.target_ret) for row in labelled]
    y_dir = [1 if row.target_ret > 0 else 0 for row in labelled]
    ridge = Ridge(lam=lam).fit(X, y_ret)
    logistic = Logistic().fit(X, y_dir)

    latest_day: dict[str, date] = {}
    for row in daily:
        if row.symbol not in latest_day or row.day > latest_day[row.symbol]:
            latest_day[row.symbol] = row.day
    latest: list[dict] = []
    for row in daily:
        if latest_day.get(row.symbol) != row.day:
            continue
        ret = ridge.predict_one(row.x)
        probability = logistic.predict_proba_one(row.x)
        latest.append(
            {
                "symbol": row.symbol,
                "day": row.day.isoformat(),
                "close": row.close,
                "pred_ret": float(ret),
                "prob": float(probability),
                "direction": "up" if ret > 0 else "down",
            }
        )
    latest.sort(key=lambda item: item["symbol"])
    return latest
