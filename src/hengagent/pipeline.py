"""End-to-end orchestration: ingest -> normalise -> score -> features -> validate -> report."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import AUTHOR_EMAIL, AUTHOR_NAME, PROJECT_NAME, VERSION
from .config import Config
from .daily import build_daily_rows, evaluate_daily, latest_daily_predictions
from .features import FEATURE_NAMES, PRICE_FEATURES, SENTIMENT_FEATURES, build_features, support_resistance
from .ingest import free, prices, synthetic
from .model import evaluate, evaluate_subset, fit_full
from .models import Bar, News, Post
from .normalize import (
    AliasIndex,
    dedupe_news,
    dedupe_posts,
    normalize_exa,
    normalize_lihkg,
    normalize_naver,
    normalize_telegram,
)
from .report import render_report, write_report
from .sentiment import make_scorer, score_news, score_posts
from .util import LOG, ensure_dir, iso, write_json, write_jsonl
from .validation import walk_forward

DEMO_DAYS = 10
DEMO_BARS_PER_DAY = 6
DEFAULT_MAX_COST_USD = 0.0


@dataclass
class RunResult:
    report_path: Path
    metrics_path: Path
    predictions_path: Path
    manifest_path: Path
    metrics: dict[str, Any]
    manifest: dict[str, Any]


def _synthetic_bundle(config: Config, days: int) -> tuple[list[dict], list[dict], list[dict], list[dict], list[Bar]]:
    data = synthetic.generate(
        config.assets,
        seed=config.seed,
        days=days,
        bars_per_day=DEMO_BARS_PER_DAY,
    )
    return data.lihkg, data.naver, data.telegram, data.exa, data.bars


def _live_bundle(
    config: Config, out_dir: Path, days: int
) -> tuple[list[dict], list[dict], list[dict], list[dict], list[Bar]]:
    """Live data from public endpoints only. No key, no account, no spend."""
    estimate, plan = free.assert_within_budget(config, 1.0)
    for entry in plan:
        LOG.info(
            "source %-8s items=%-4d est=$%.2f %s (%s)",
            entry["source"],
            entry["items"],
            entry["estimate_usd"],
            entry["endpoint"],
            entry["price_note"],
        )
    LOG.info("free lane: worst-case spend $%.2f", estimate)

    cache = out_dir / "cache"
    LOG.info("fetching LIHKG threads (public api_v2)")
    lihkg_raw = free.fetch_lihkg(config, days=days, cache_dir=cache)
    LOG.info("fetching Naver discussions (public front-api)")
    naver_raw = free.fetch_naver(config, days=days, cache_dir=cache)
    LOG.info("fetching Telegram channel previews (public t.me/s)")
    telegram_raw = free.fetch_telegram(config, days=days, cache_dir=cache)
    LOG.info("fetching news (Yahoo RSS / Google News RSS)")
    news_raw = free.fetch_news(config, days=days, cache_dir=cache)
    LOG.info("fetching price bars (Yahoo chart v8)")
    bars = prices.fetch_all(config, cache_dir=cache)
    return lihkg_raw, naver_raw, telegram_raw, news_raw, bars


def build_dataset(
    config: Config,
    *,
    mode: str,
    out_dir: Path,
    days: int,
) -> tuple[list[Post], list[News], list[Bar]]:
    if mode == "demo":
        lihkg_raw, naver_raw, telegram_raw, news_raw, bars = _synthetic_bundle(config, days)
    elif mode == "live":
        lihkg_raw, naver_raw, telegram_raw, news_raw, bars = _live_bundle(config, out_dir, days)
    else:
        raise ValueError(f"unknown mode: {mode!r}")

    index = AliasIndex(config.assets)
    posts = (
        normalize_lihkg(lihkg_raw, index)
        + normalize_naver(naver_raw, config, index)
        + normalize_telegram(telegram_raw, config, index)
    )
    news = normalize_exa(news_raw, config, index)
    posts = dedupe_posts(posts)
    news = dedupe_news(news)
    bars = sorted(bars, key=lambda bar: (bar.symbol, bar.ts))
    return posts, news, bars


def _post_counts(posts: list[Post]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for post in posts:
        row = counts.setdefault(post.asset, {})
        row[post.source] = row.get(post.source, 0) + 1
    return counts


def _latest_snapshot(
    config: Config,
    bars: list[Bar],
    rows: list,
    fitted,
    daily_latest: list[dict],
    post_counts: dict[str, dict[str, int]],
) -> list[dict]:
    asset_map = config.by_symbol
    bars_by_symbol: dict[str, list[Bar]] = {}
    for bar in bars:
        bars_by_symbol.setdefault(bar.symbol, []).append(bar)

    daily_by_symbol = {item["symbol"]: item for item in daily_latest}
    latest_rows = {row.symbol: row for row in rows if row.target_ret is None}
    items: list[dict] = []

    for symbol, row in latest_rows.items():
        asset = asset_map.get(symbol)
        if asset is None:
            continue
        series = sorted(bars_by_symbol.get(symbol, []), key=lambda bar: bar.ts)
        if not series:
            continue

        predicted_ret = fitted.ridge.predict_one(row.x)
        probability = fitted.logistic.predict_proba_one(row.x)

        if predicted_ret > 1e-4:
            direction = "up"
        elif predicted_ret < -1e-4:
            direction = "down"
        else:
            direction = "flat"

        # Transaction-cost band: a signal must clear 10 bp before a position.
        if probability >= 0.55 and predicted_ret > 0.0010:
            position = "long"
        elif probability <= 0.45 and predicted_ret < -0.0010:
            position = "short"
        else:
            position = "flat"

        levels = support_resistance(series, lookback=min(12, len(series)))
        counts = post_counts.get(symbol, {})
        daily = daily_by_symbol.get(symbol, {})
        items.append(
            {
                "symbol": symbol,
                "name": asset.name,
                "exchange": asset.exchange,
                "price": round(series[-1].close, 4),
                "price_ts": series[-1].ts,
                "change": float(row.features.get("ret_1", 0.0)),
                "sentiment": float(row.features.get("sent_eng", 0.0)),
                "mentions": int(row.mentions),
                "mentions_by_source": {
                    "lihkg": int(counts.get("lihkg", 0)),
                    "naver": int(counts.get("naver", 0)),
                    "telegram": int(counts.get("telegram", 0)),
                },
                "direction": direction,
                "position": position,
                "pred_ret": predicted_ret,
                "prob": probability,
                "support": levels["support"],
                "resistance": levels["resistance"],
                "daily_dir": daily.get("direction", ""),
                "daily_ret": daily.get("pred_ret"),
                "daily_prob": daily.get("prob"),
                "spark": [bar.close for bar in series[-24:]],
                "spark_ts": [bar.ts for bar in series[-24:]],
                "sent_series": [float(item.features.get("sent_eng", 0.0)) for item in rows if item.symbol == symbol][-24:],
            }
        )

    items.sort(key=lambda item: (item["exchange"], -item["mentions"], item["symbol"]))
    return items


def _write_predictions(path: Path, predictions: list[dict]) -> None:
    fields = [
        "symbol",
        "ts",
        "y_dir",
        "y_ret",
        "ridge_ret",
        "ridge_dir",
        "logistic_prob",
        "logistic_dir",
        "majority_dir",
        "momentum_dir",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in predictions:
            writer.writerow(
                {
                    "symbol": row["symbol"],
                    "ts": iso(row["ts"]),
                    "y_dir": row["y_dir"],
                    "y_ret": f"{row['y_ret']:.8f}",
                    "ridge_ret": f"{row['ridge_ret']:.8f}",
                    "ridge_dir": row["ridge_dir"],
                    "logistic_prob": f"{row['logistic_prob']:.6f}",
                    "logistic_dir": row["logistic_dir"],
                    "majority_dir": row["majority_dir"],
                    "momentum_dir": row["momentum_dir"],
                }
            )


def _write_tickers(path: Path, latest: list[dict]) -> None:
    fields = [
        "exchange",
        "ticker",
        "asset_name",
        "price",
        "price_ts_utc",
        "sentiment",
        "direction",
        "position",
        "position_rule",
        "support",
        "resistance",
        "sr_method",
        "mentions_lihkg",
        "mentions_naver",
        "mentions_telegram",
        "mentions_total",
        "pred_next_bar_ret_bp",
        "prob_up_next_bar",
        "pred_next_day_direction",
        "pred_next_day_ret_bp",
        "prob_up_next_day",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in latest:
            counts = item.get("mentions_by_source", {})
            daily_ret = item.get("daily_ret")
            writer.writerow(
                {
                    "exchange": item["exchange"],
                    "ticker": item["symbol"],
                    "asset_name": item["name"],
                    "price": f"{item['price']:.4f}",
                    "price_ts_utc": iso(item["price_ts"]),
                    "sentiment": f"{item['sentiment']:+.4f}",
                    "direction": item["direction"],
                    "position": item["position"],
                    "position_rule": "long if P(up)>=0.55 and pred>+10bp; short if P(up)<=0.45 and pred<-10bp; else flat",
                    "support": f"{item['support']:.4f}",
                    "resistance": f"{item['resistance']:.4f}",
                    "sr_method": "recent 12-bar swing high/low clipped by classic pivot S1/R1",
                    "mentions_lihkg": counts.get("lihkg", 0),
                    "mentions_naver": counts.get("naver", 0),
                    "mentions_telegram": counts.get("telegram", 0),
                    "mentions_total": item["mentions"],
                    "pred_next_bar_ret_bp": f"{item['pred_ret'] * 10000:+.1f}",
                    "prob_up_next_bar": f"{item['prob']:.4f}",
                    "pred_next_day_direction": item.get("daily_dir", ""),
                    "pred_next_day_ret_bp": f"{daily_ret * 10000:+.1f}" if daily_ret is not None else "",
                    "prob_up_next_day": f"{item['daily_prob']:.4f}" if item.get("daily_prob") is not None else "",
                }
            )


def _window(bars: list[Bar]) -> str:
    stamps = sorted({bar.ts for bar in bars})
    if not stamps:
        return "no bars"
    return f"{stamps[0]:%Y-%m-%d %H:%M} → {stamps[-1]:%Y-%m-%d %H:%M} UTC"


def _live_meta() -> dict:
    return {
        "cost_usd": 0.0,
        "paid_services": [],
        "keys_required": [],
        "license_note": "public endpoints, fetched politely and cached by day",
    }


def run_pipeline(
    config: Config,
    *,
    mode: str = "demo",
    out_dir: Path | str = "out",
    days: int = DEMO_DAYS,
) -> RunResult:
    target = Path(out_dir)
    ensure_dir(target)

    posts, news, bars = build_dataset(config, mode=mode, out_dir=target, days=days)
    if not bars:
        raise RuntimeError("no price bars were produced; refusing to train on nothing")
    if not posts and not news:
        LOG.warning("no social posts or news were matched to the asset table; features will be price-only")

    scorer = make_scorer()
    LOG.info("scoring %d posts and %d news docs with %s", len(posts), len(news), scorer.method)
    score_posts(posts, scorer)
    score_news(news, scorer)

    rows = build_features(config.assets, posts, news, bars, bar_minutes=config.bar_minutes)
    if not rows:
        raise RuntimeError("feature construction produced zero rows")

    validation_cfg = config.sources.get("validation", {})
    min_train = int(validation_cfg.get("minTrain", 40))
    embargo = int(validation_cfg.get("embargoBars", 1))
    splits = walk_forward(
        rows,
        min_train=min_train,
        embargo_bars=embargo,
        bar_minutes=config.bar_minutes,
    )
    LOG.info("walk-forward: %d splits over %d feature rows", len(splits), len(rows))
    metrics = evaluate(rows, splits, feature_names=FEATURE_NAMES, seed=config.seed)

    ablation = {
        "price_only": evaluate_subset(
            rows, splits, feature_names=FEATURE_NAMES, keep=PRICE_FEATURES, seed=config.seed
        ),
        "sentiment_only": evaluate_subset(
            rows, splits, feature_names=FEATURE_NAMES, keep=SENTIMENT_FEATURES, seed=config.seed
        ),
        "both": evaluate_subset(
            rows, splits, feature_names=FEATURE_NAMES, keep=FEATURE_NAMES, seed=config.seed
        ),
    }
    LOG.info(
        "ablation: price-only %.3f | sentiment-only %.3f | both %.3f",
        (ablation["price_only"].get("ridge") or {}).get("accuracy", 0.0),
        (ablation["sentiment_only"].get("ridge") or {}).get("accuracy", 0.0),
        (ablation["both"].get("ridge") or {}).get("accuracy", 0.0),
    )
    metrics["ablation"] = ablation

    daily_rows = build_daily_rows(config.assets, bars, rows)
    daily_metrics = evaluate_daily(daily_rows, min_train=int(validation_cfg.get("minDailyTrain", 40)))
    daily_latest = latest_daily_predictions(daily_rows)
    LOG.info("daily walk-forward: %d predictions over %d dates", daily_metrics["n"], len({row.day for row in daily_rows}))

    post_counts = _post_counts(posts)
    fitted = fit_full(rows, feature_names=FEATURE_NAMES)
    latest = _latest_snapshot(config, bars, rows, fitted, daily_latest, post_counts)

    generated_at = datetime.now(timezone.utc)
    markup = render_report(
        config=config,
        posts=posts,
        news=news,
        latest=latest,
        metrics=metrics,
        daily=daily_metrics,
        mode=mode,
        generated_at=generated_at,
        window=_window(bars),
        ablation=ablation,
    )

    report_path = write_report(target / "report.html", markup)
    metrics_path = write_json(
        target / "metrics.json",
        {
            "mode": mode,
            "n": metrics.get("n", 0),
            "splits": len(splits),
            "features": list(FEATURE_NAMES),
            "methods": metrics.get("methods", {}),
            "importance": metrics.get("importance", []),
            "ablation": ablation,
            "daily": {
                "n": daily_metrics.get("n", 0),
                "methods": daily_metrics.get("methods", {}),
                "per_asset": daily_metrics.get("per_asset", []),
                "per_exchange": daily_metrics.get("per_exchange", []),
            },
        },
    )
    predictions_path = target / "predictions.csv"
    _write_predictions(predictions_path, metrics.get("predictions", []))
    tickers_path = target / "tickers.csv"
    _write_tickers(tickers_path, latest)

    write_jsonl(target / "posts.jsonl", posts)
    write_jsonl(target / "news.jsonl", news)
    write_jsonl(target / "bars.jsonl", bars)

    manifest = {
        "project": PROJECT_NAME,
        "version": VERSION,
        "author": {"name": AUTHOR_NAME, "email": AUTHOR_EMAIL},
        "mode": mode,
        "data_label": "LIVE" if mode == "live" else "DEMO (synthetic)",
        "generated_at": iso(generated_at),
        "seed": config.seed,
        "days": days,
        "bar_minutes": config.bar_minutes,
        "window": _window(bars),
        "assets": [asset.symbol for asset in config.assets],
        "counts": {
            "posts": len(posts),
            "news": len(news),
            "bars": len(bars),
            "feature_rows": len(rows),
            "splits": len(splits),
            "predictions": metrics.get("n", 0),
            "daily_predictions": daily_metrics.get("n", 0),
        },
        "posts_by_source": {
            source: sum(1 for post in posts if post.source == source)
            for source in ("lihkg", "naver", "telegram")
        },
        "sources": {
            "social": ["lihkg:api_v2", "naver:front-api", "telegram:t.me/s"] if mode == "live" else ["synthetic"],
            "news": ["yahoo-rss", "google-news-rss"] if mode == "live" else ["synthetic"],
            "prices": ["yahoo-chart-v8"] if mode == "live" else ["synthetic"],
        },
        "endpoints": free.cost_plan(config)[1] if mode == "live" else [],
        "cost_usd": 0.0,
        "validation": {"min_train": min_train, "embargo_bars": embargo, "bar_minutes": config.bar_minutes},
        "live": _live_meta() if mode == "live" else {"cost_usd": 0.0, "paid_services": [], "keys_required": []},
    }
    manifest_path = write_json(target / "manifest.json", manifest)

    return RunResult(
        report_path=report_path,
        metrics_path=metrics_path,
        predictions_path=predictions_path,
        manifest_path=manifest_path,
        metrics=metrics,
        manifest=manifest,
    )
