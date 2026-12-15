"""Models, baselines and metrics. Pure stdlib so the pipeline runs anywhere."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Iterable, Sequence

from .models import FeatureRow
from .validation import Split


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    """Gauss-Jordan with partial pivoting; ridge regularisation keeps it sane."""
    size = len(matrix)
    work = [row[:] + [vector[index]] for index, row in enumerate(matrix)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(work[row][column]))
        if abs(work[pivot][column]) < 1e-12:
            work[pivot][column] = 1e-12
        work[column], work[pivot] = work[pivot], work[column]
        divisor = work[column][column]
        for j in range(column, size + 1):
            work[column][j] /= divisor
        for row in range(size):
            if row == column:
                continue
            factor = work[row][column]
            if factor == 0.0:
                continue
            for j in range(column, size + 1):
                work[row][j] -= factor * work[column][j]
    return [work[index][size] for index in range(size)]


def _scaler(X: Sequence[Sequence[float]]) -> tuple[list[float], list[float]]:
    count = len(X)
    width = len(X[0]) if count else 0
    means = [sum(row[j] for row in X) / count for j in range(width)]
    stds = []
    for j in range(width):
        variance = sum((row[j] - means[j]) ** 2 for row in X) / count
        stds.append(math.sqrt(variance) if variance > 0 else 1.0)
    return means, stds


def _scale(row: Sequence[float], means: Sequence[float], stds: Sequence[float]) -> list[float]:
    return [(value - mean) / std for value, mean, std in zip(row, means, stds)]


class Ridge:
    def __init__(self, lam: float = 2.0):
        self.lam = lam
        self.means: list[float] = []
        self.stds: list[float] = []
        self.weights: list[float] = []
        self.intercept = 0.0

    def fit(self, X: Sequence[Sequence[float]], y: Sequence[float]) -> "Ridge":
        if not X or not y:
            raise ValueError("ridge needs non-empty training data")
        width = len(X[0])
        self.means, self.stds = _scaler(X)
        scaled = [_scale(row, self.means, self.stds) for row in X]
        self.intercept = sum(y) / len(y)
        xtx = [[0.0] * width for _ in range(width)]
        xty = [0.0] * width
        for row, target in zip(scaled, y):
            centered = target - self.intercept
            for i in range(width):
                xty[i] += row[i] * centered
                for j in range(width):
                    xtx[i][j] += row[i] * row[j]
        for i in range(width):
            xtx[i][i] += self.lam
        self.weights = _solve(xtx, xty)
        return self

    def predict_one(self, row: Sequence[float]) -> float:
        scaled = _scale(row, self.means, self.stds)
        return self.intercept + sum(weight * value for weight, value in zip(self.weights, scaled))

    def predict(self, X: Sequence[Sequence[float]]) -> list[float]:
        return [self.predict_one(row) for row in X]

    def importance(self, names: Sequence[str]) -> list[dict]:
        pairs = [{"feature": name, "weight": round(weight, 5)} for name, weight in zip(names, self.weights)]
        pairs.sort(key=lambda item: abs(item["weight"]), reverse=True)
        return pairs


def _sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-value)
        return 1.0 / (1.0 + z)
    z = math.exp(value)
    return z / (1.0 + z)


class Logistic:
    """L2 logistic regression fitted by IRLS (Newton steps).

    Newton converges in ~6-10 iterations on 13 features, which matters because
    walk-forward refits the model once per out-of-sample timestamp.
    """

    def __init__(self, iterations: int = 12, lam: float = 0.5, tol: float = 1e-6):
        self.iterations = iterations
        self.lam = lam
        self.tol = tol
        self.means: list[float] = []
        self.stds: list[float] = []
        self.weights: list[float] = []

    def fit(self, X: Sequence[Sequence[float]], y: Sequence[int]) -> "Logistic":
        if not X or not y:
            raise ValueError("logistic needs non-empty training data")
        width = len(X[0])
        self.means, self.stds = _scaler(X)
        design = [[1.0] + _scale(row, self.means, self.stds) for row in X]
        size = width + 1
        base = min(max(sum(y) / len(y), 1e-4), 1.0 - 1e-4)
        self.weights = [math.log(base / (1.0 - base))] + [0.0] * width

        for _ in range(self.iterations):
            gradient = [0.0] * size
            hessian = [[0.0] * size for _ in range(size)]
            for row, target in zip(design, y):
                probability = _sigmoid(sum(weight * value for weight, value in zip(self.weights, row)))
                variance = max(probability * (1.0 - probability), 1e-8)
                residual = probability - target
                for i in range(size):
                    gradient[i] += residual * row[i]
                    hessian[i][i] += variance * row[i] * row[i]
                    for j in range(i + 1, size):
                        cell = variance * row[i] * row[j]
                        hessian[i][j] += cell
                        hessian[j][i] += cell
            for i in range(1, size):
                gradient[i] += self.lam * self.weights[i]
                hessian[i][i] += self.lam
            step = _solve([row[:] for row in hessian], gradient)
            self.weights = [weight - delta for weight, delta in zip(self.weights, step)]
            if max(abs(delta) for delta in step) < self.tol:
                break
        return self

    def predict_proba_one(self, row: Sequence[float]) -> float:
        scaled = [1.0] + _scale(row, self.means, self.stds)
        return _sigmoid(sum(weight * value for weight, value in zip(self.weights, scaled)))

    def predict_proba(self, X: Sequence[Sequence[float]]) -> list[float]:
        return [self.predict_proba_one(row) for row in X]


def accuracy(truth: Sequence[int], predicted: Sequence[int]) -> float:
    if not truth:
        return 0.0
    return sum(1 for a, b in zip(truth, predicted) if a == b) / len(truth)


def balanced_accuracy(truth: Sequence[int], predicted: Sequence[int]) -> float:
    recalls = []
    for label in (0, 1):
        indexes = [index for index, value in enumerate(truth) if value == label]
        if indexes:
            recalls.append(sum(1 for index in indexes if predicted[index] == label) / len(indexes))
    return sum(recalls) / len(recalls) if recalls else 0.0


def mae(truth: Sequence[float], predicted: Sequence[float]) -> float:
    if not truth:
        return 0.0
    return sum(abs(a - b) for a, b in zip(truth, predicted)) / len(truth)


def _ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    index = 0
    while index < len(order):
        end = index
        while end + 1 < len(order) and values[order[end + 1]] == values[order[index]]:
            end += 1
        average = (index + end) / 2.0 + 1.0
        for cursor in range(index, end + 1):
            ranks[order[cursor]] = average
        index = end + 1
    return ranks


def spearman(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) < 2 or len(right) < 2:
        return 0.0
    rx = _ranks(left)
    ry = _ranks(right)
    mx = sum(rx) / len(rx)
    my = sum(ry) / len(ry)
    numerator = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    denominator = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return numerator / denominator if denominator else 0.0


def bootstrap_ci(values: Sequence[float], *, iterations: int = 1000, seed: int = 7, alpha: float = 0.05) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    rng = random.Random(seed)
    count = len(values)
    stats = []
    for _ in range(iterations):
        total = sum(values[rng.randrange(count)] for _ in range(count))
        stats.append(total / count)
    stats.sort()
    low = stats[max(0, int((alpha / 2.0) * iterations) - 1)]
    high = stats[min(iterations - 1, int((1.0 - alpha / 2.0) * iterations))]
    return low, high


def _summarize(
    truth: Sequence[int],
    predicted: Sequence[int],
    *,
    truth_ret: Sequence[float] | None = None,
    predicted_ret: Sequence[float] | None = None,
    seed: int = 7,
) -> dict:
    hit = [1.0 if a == b else 0.0 for a, b in zip(truth, predicted)]
    low, high = bootstrap_ci(hit, seed=seed)
    summary = {
        "n": len(truth),
        "accuracy": round(accuracy(truth, predicted), 4),
        "balanced_accuracy": round(balanced_accuracy(truth, predicted), 4),
        "ci_low": round(low, 4),
        "ci_high": round(high, 4),
    }
    if truth_ret is not None and predicted_ret is not None:
        summary["mae"] = round(mae(truth_ret, predicted_ret), 6)
        summary["ic"] = round(spearman(predicted_ret, truth_ret), 4)
    return summary


@dataclass
class FittedModels:
    ridge: Ridge
    logistic: Logistic
    importance: list[dict]


def fit_full(rows: Iterable[FeatureRow], *, feature_names: Sequence[str], lam: float = 2.0) -> FittedModels:
    labeled = [row for row in rows if row.target_ret is not None]
    if not labeled:
        raise ValueError("no labelled rows to fit")
    X = [row.x for row in labeled]
    y_ret = [float(row.target_ret) for row in labeled]
    y_dir = [int(row.target_dir) for row in labeled]
    ridge = Ridge(lam=lam).fit(X, y_ret)
    logistic = Logistic().fit(X, y_dir)
    return FittedModels(ridge=ridge, logistic=logistic, importance=ridge.importance(feature_names))


def evaluate_subset(
    rows: list[FeatureRow],
    splits: Sequence[Split],
    *,
    feature_names: Sequence[str],
    keep: Sequence[str],
    lam: float = 2.0,
    seed: int = 7,
) -> dict:
    """Same walk-forward splits, a named subset of feature columns.

    Used for the ablation table: price-only, sentiment-only, and both. Splits,
    embargo and targets are untouched, so the only variable is the feature set.
    """
    index = [position for position, name in enumerate(feature_names) if name in set(keep)]
    if not index:
        return {"n": 0, "features": 0, "ridge": {}, "logistic": {}}

    truth_dir: list[int] = []
    truth_ret: list[float] = []
    ridge_dir: list[int] = []
    ridge_ret: list[float] = []
    logistic_dir: list[int] = []

    for split in splits:
        train = [rows[position] for position in split.train]
        test = [rows[position] for position in split.test]
        if not train or not test:
            continue
        X_train = [[row.x[position] for position in index] for row in train]
        X_test = [[row.x[position] for position in index] for row in test]
        ridge = Ridge(lam=lam).fit(X_train, [float(row.target_ret) for row in train])
        logistic = Logistic().fit(X_train, [int(row.target_dir) for row in train])
        predicted = ridge.predict(X_test)
        probabilities = logistic.predict_proba(X_test)
        for row, value, probability in zip(test, predicted, probabilities):
            truth_dir.append(int(row.target_dir))
            truth_ret.append(float(row.target_ret))
            ridge_dir.append(1 if value > 0 else 0)
            ridge_ret.append(value)
            logistic_dir.append(1 if probability >= 0.5 else 0)

    if not truth_dir:
        return {"n": 0, "features": len(index), "ridge": {}, "logistic": {}}

    return {
        "n": len(truth_dir),
        "features": len(index),
        "ridge": _summarize(
            truth_dir,
            ridge_dir,
            truth_ret=truth_ret,
            predicted_ret=ridge_ret,
            seed=seed,
        ),
        "logistic": _summarize(truth_dir, logistic_dir, seed=seed),
    }


def evaluate(
    rows: list[FeatureRow],
    splits: Sequence[Split],
    *,
    feature_names: Sequence[str],
    lam: float = 2.0,
    seed: int = 7,
) -> dict:
    predictions: list[dict] = []
    for split in splits:
        train = [rows[index] for index in split.train]
        test = [rows[index] for index in split.test]
        if not train or not test:
            continue
        X_train = [row.x for row in train]
        y_ret = [float(row.target_ret) for row in train]
        y_dir = [int(row.target_dir) for row in train]
        ridge = Ridge(lam=lam).fit(X_train, y_ret)
        logistic = Logistic().fit(X_train, y_dir)
        predicted_ret = ridge.predict([row.x for row in test])
        probabilities = logistic.predict_proba([row.x for row in test])
        majority = 1 if (sum(y_dir) / len(y_dir)) >= 0.5 else 0
        for row, prediction, probability in zip(test, predicted_ret, probabilities):
            predictions.append(
                {
                    "symbol": row.symbol,
                    "ts": row.ts,
                    "y_dir": int(row.target_dir),
                    "y_ret": float(row.target_ret),
                    "ridge_ret": prediction,
                    "ridge_dir": 1 if prediction > 0 else 0,
                    "logistic_prob": probability,
                    "logistic_dir": 1 if probability >= 0.5 else 0,
                    "majority_dir": majority,
                    "momentum_dir": 1 if row.features.get("ret_1", 0.0) > 0 else 0,
                    "long_dir": 1,
                }
            )

    if not predictions:
        return {"n": 0, "methods": {}, "predictions": [], "importance": []}

    truth_dir = [row["y_dir"] for row in predictions]
    truth_ret = [row["y_ret"] for row in predictions]
    methods = {
        "ridge": _summarize(
            truth_dir,
            [row["ridge_dir"] for row in predictions],
            truth_ret=truth_ret,
            predicted_ret=[row["ridge_ret"] for row in predictions],
            seed=seed,
        ),
        "logistic": _summarize(truth_dir, [row["logistic_dir"] for row in predictions], seed=seed),
        "majority": _summarize(truth_dir, [row["majority_dir"] for row in predictions], seed=seed),
        "momentum": _summarize(truth_dir, [row["momentum_dir"] for row in predictions], seed=seed),
        "always_long": _summarize(truth_dir, [row["long_dir"] for row in predictions], seed=seed),
    }

    fitted = fit_full(rows, feature_names=feature_names, lam=lam)
    return {
        "n": len(predictions),
        "methods": methods,
        "predictions": predictions,
        "importance": fitted.importance,
    }
