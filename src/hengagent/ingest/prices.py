"""Yahoo Finance chart ingestion (public, no key, no third-party dependency)."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlencode

from ..models import Asset, Bar
from ..util import LOG, cache_json, http_json

YAHOO_HOSTS = ("query2.finance.yahoo.com", "query1.finance.yahoo.com")
YAHOO_PATH = "/v8/finance/chart/{symbol}"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36"
)


def _chart_url(symbol: str, interval: str, range_: str, host: str = YAHOO_HOSTS[0]) -> str:
    query = urlencode({"interval": interval, "range": range_})
    return f"https://{host}{YAHOO_PATH.format(symbol=symbol)}?{query}"


def _at(series: Sequence[Any] | None, index: int, default: Any = None) -> Any:
    if not series or index >= len(series):
        return default
    value = series[index]
    return default if value is None else value


def _parse(symbol: str, payload: dict) -> list[Bar]:
    chart = (payload or {}).get("chart") or {}
    results = chart.get("result") or []
    if not results:
        error = chart.get("error") or {}
        raise RuntimeError(f"yahoo returned no data for {symbol}: {error}")
    result = results[0]
    timestamps = result.get("timestamp") or []
    quotes = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quotes.get("close") or []
    bars: list[Bar] = []
    for index, stamp in enumerate(timestamps):
        close = _at(closes, index)
        if close is None:
            continue
        bars.append(
            Bar(
                symbol=symbol,
                ts=datetime.fromtimestamp(int(stamp), tz=timezone.utc),
                open=float(_at(quotes.get("open"), index, close)),
                high=float(_at(quotes.get("high"), index, close)),
                low=float(_at(quotes.get("low"), index, close)),
                close=float(close),
                volume=float(_at(quotes.get("volume"), index, 0.0)),
            )
        )
    bars.sort(key=lambda bar: bar.ts)
    return bars


def fetch_bars(
    asset: Asset,
    *,
    interval: str = "60m",
    range_: str = "10d",
    cache_dir: Path | None = None,
) -> list[Bar]:
    if cache_dir is not None:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        key = f"yahoo:{asset.symbol}:{interval}:{range_}:{day}"

        def produce() -> list[dict]:
            return [bar.to_dict() for bar in _fetch(asset, interval, range_)]

        raw = cache_json(cache_dir, key, produce)
        return [Bar.from_dict(row) for row in raw]

    return _fetch(asset, interval, range_)


def _fetch(asset: Asset, interval: str, range_: str) -> list[Bar]:
    last_error: Exception | None = None
    for host in YAHOO_HOSTS:
        LOG.info("yahoo chart %s (%s/%s) via %s", asset.symbol, interval, range_, host)
        try:
            payload = http_json(
                "GET",
                _chart_url(asset.symbol, interval, range_, host),
                headers={"User-Agent": BROWSER_UA, "Accept": "application/json"},
                timeout=45,
                retries=1,
                backoff=2.5,
            )
            return _parse(asset.symbol, payload or {})
        except (RuntimeError, OSError) as exc:
            last_error = exc
            LOG.info("yahoo host %s failed for %s: %s", host, asset.symbol, exc)
            time.sleep(1.2)
    raise RuntimeError(f"yahoo chart failed for {asset.symbol}: {last_error}")


def fetch_all(config, *, cache_dir: Path | None = None) -> list[Bar]:
    prices_cfg = config.sources.get("prices", {})
    interval = str(prices_cfg.get("interval", "60m"))
    range_ = str(prices_cfg.get("range", "10d"))
    bars: list[Bar] = []
    for asset in config.assets:
        bars.extend(fetch_bars(asset, interval=interval, range_=range_, cache_dir=cache_dir))
        time.sleep(0.8)
    return bars
