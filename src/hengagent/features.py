"""Feature engineering: social + news aggregates aligned to price bars.

No look-ahead: every feature for bar *t* is computable at that bar's close,
and the target is the return from *t* to *t+1*.
"""

from __future__ import annotations

import bisect
import math
from datetime import datetime, timedelta
from typing import Iterable

from .models import Asset, Bar, FeatureRow, News, Post

SOCIAL_SOURCES: tuple[str, ...] = ("lihkg", "naver", "telegram")

FEATURE_NAMES: tuple[str, ...] = (
    "sent_mean",
    "sent_eng",
    "sent_disp",
    "log_mentions",
    "mention_vel",
    "log_reach",
    "news_sent",
    "divergence",
    "ret_1",
    "ret_3",
    "vol_5",
    "volume_z",
    "has_news",
    "sent_lihkg",
    "sent_naver",
    "sent_telegram",
    "log_mentions_lihkg",
    "log_mentions_naver",
    "log_mentions_telegram",
)

# Ablation groups. Price features are computable from the bar series alone;
# every remaining column is text-derived. Splitting them lets the report answer
# "does sentiment add anything over the price series" on identical splits.
PRICE_FEATURES: tuple[str, ...] = ("ret_1", "ret_3", "vol_5", "volume_z")
SENTIMENT_FEATURES: tuple[str, ...] = tuple(
    name for name in FEATURE_NAMES if name not in PRICE_FEATURES
)


def _mean(values: Iterable[float]) -> float:
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def _std(values: Iterable[float]) -> float:
    values = list(values)
    if len(values) < 2:
        return 0.0
    mu = _mean(values)
    return math.sqrt(sum((value - mu) ** 2 for value in values) / len(values))


def _engagement(post: Post) -> float:
    raw = (
        1.0
        + post.likes
        + 2.0 * post.replies
        + 0.01 * post.views
        + 0.02 * post.followers
    )
    return max(1.0, math.log1p(raw))


def _finite(value: float) -> float:
    return value if math.isfinite(value) else 0.0


def _bucket(items: list, starts: list[datetime], ends: list[datetime]) -> list[list]:
    buckets: list[list] = [[] for _ in ends]
    for item in items:
        stamp = item.created_at if isinstance(item, Post) else item.published_at
        if stamp < starts[0] or stamp > ends[-1]:
            continue
        index = bisect.bisect_left(ends, stamp)
        if 0 <= index < len(buckets):
            buckets[index].append(item)
    return buckets


def _price_features(bars: list[Bar], index: int) -> dict[str, float]:
    close = bars[index].close
    previous = bars[index - 1].close if index >= 1 else close
    ret_1 = close / previous - 1.0 if previous else 0.0
    anchor = bars[max(0, index - 3)].close
    ret_3 = close / anchor - 1.0 if anchor else 0.0
    returns = []
    for cursor in range(max(1, index - 4), index + 1):
        prior = bars[cursor - 1].close
        if prior:
            returns.append(bars[cursor].close / prior - 1.0)
    vol_5 = _std(returns)
    volumes = [bar.volume for bar in bars[max(0, index - 4): index + 1]]
    vol_mu = _mean(volumes)
    vol_sd = _std(volumes)
    volume_z = (bars[index].volume - vol_mu) / vol_sd if vol_sd > 0 else 0.0
    return {"ret_1": ret_1, "ret_3": ret_3, "vol_5": vol_5, "volume_z": volume_z}


def build_features(
    assets: Iterable[Asset],
    posts: Iterable[Post],
    news: Iterable[News],
    bars: Iterable[Bar],
    *,
    bar_minutes: int = 60,
) -> list[FeatureRow]:
    posts_by_asset: dict[str, list[Post]] = {}
    for post in posts:
        posts_by_asset.setdefault(post.asset, []).append(post)
    news_by_asset: dict[str, list[News]] = {}
    for item in news:
        news_by_asset.setdefault(item.asset, []).append(item)
    bars_by_asset: dict[str, list[Bar]] = {}
    for bar in bars:
        bars_by_asset.setdefault(bar.symbol, []).append(bar)

    delta = timedelta(minutes=bar_minutes)
    rows: list[FeatureRow] = []

    for asset in assets:
        series = sorted(bars_by_asset.get(asset.symbol, []), key=lambda bar: bar.ts)
        if len(series) < 3:
            continue
        ends = [bar.ts + delta for bar in series]
        starts = [bar.ts for bar in series]
        post_buckets = _bucket(posts_by_asset.get(asset.symbol, []), starts, ends)
        news_buckets = _bucket(news_by_asset.get(asset.symbol, []), starts, ends)

        mention_history: list[int] = []

        for index, bar in enumerate(series):
            bucket_posts = post_buckets[index]
            bucket_news = news_buckets[index]
            scores = [post.score if post.score is not None else 0.0 for post in bucket_posts]
            weights = [_engagement(post) for post in bucket_posts]
            total_weight = sum(weights)
            per_source: dict[str, tuple[float, int]] = {}
            for name in SOCIAL_SOURCES:
                subset = [post for post in bucket_posts if post.source == name]
                subset_scores = [post.score if post.score is not None else 0.0 for post in subset]
                per_source[name] = (_mean(subset_scores), len(subset))

            sent_mean = _mean(scores)
            sent_eng = (
                sum(score * weight for score, weight in zip(scores, weights)) / total_weight
                if total_weight
                else 0.0
            )
            sent_disp = _std(scores)
            mentions = len(bucket_posts)
            recent = mention_history[-3:]
            baseline_mentions = _mean(recent) if recent else 0.0
            mention_vel = math.log1p(mentions) - math.log1p(baseline_mentions)
            reach = _mean(math.log1p(post.followers) for post in bucket_posts) if bucket_posts else 0.0

            news_scores = [item.score if item.score is not None else 0.0 for item in bucket_news]
            news_sent = _mean(news_scores)
            has_news = 1.0 if bucket_news else 0.0
            divergence = sent_eng - news_sent if bucket_news else 0.0

            price = _price_features(series, index)
            features = {
                "sent_mean": sent_mean,
                "sent_eng": sent_eng,
                "sent_disp": sent_disp,
                "log_mentions": math.log1p(mentions),
                "mention_vel": mention_vel,
                "log_reach": reach,
                "news_sent": news_sent,
                "divergence": divergence,
                "ret_1": price["ret_1"],
                "ret_3": price["ret_3"],
                "vol_5": price["vol_5"],
                "volume_z": price["volume_z"],
                "has_news": has_news,
            }
            for name in SOCIAL_SOURCES:
                source_sent, source_count = per_source[name]
                features[f"sent_{name}"] = source_sent
                features[f"log_mentions_{name}"] = math.log1p(source_count)
                features[f"n_{name}"] = float(source_count)
            features = {key: _finite(value) for key, value in features.items()}

            if index + 1 < len(series):
                target_ret = series[index + 1].close / bar.close - 1.0
                next_close = series[index + 1].close
            else:
                target_ret = None
                next_close = None

            rows.append(
                FeatureRow(
                    symbol=asset.symbol,
                    exchange=asset.exchange,
                    ts=bar.ts,
                    x=[features[name] for name in FEATURE_NAMES],
                    target_ret=target_ret,
                    close=bar.close,
                    next_close=next_close,
                    mentions=mentions,
                    features=features,
                )
            )

            mention_history.append(mentions)

    rows.sort(key=lambda row: (row.ts, row.symbol))
    return rows


def support_resistance(bars: list[Bar], *, lookback: int = 12) -> dict[str, float]:
    """Classic pivot plus swing high/low over the recent window."""
    if not bars:
        return {"support": 0.0, "resistance": 0.0, "pivot": 0.0, "s1": 0.0, "r1": 0.0}
    window = sorted(bars, key=lambda bar: bar.ts)[-lookback:]
    last = window[-1]
    pivot = (last.high + last.low + last.close) / 3.0
    s1 = 2.0 * pivot - last.high
    r1 = 2.0 * pivot - last.low
    swing_low = min(bar.low for bar in window)
    swing_high = max(bar.high for bar in window)
    return {
        "support": round(max(swing_low, s1) if s1 < last.close else swing_low, 4),
        "resistance": round(min(swing_high, r1) if r1 > last.close else swing_high, 4),
        "pivot": round(pivot, 4),
        "s1": round(s1, 4),
        "r1": round(r1, 4),
    }
