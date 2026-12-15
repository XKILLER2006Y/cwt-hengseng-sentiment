"""Typed records shared across ingestion, features, modelling and reporting."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .util import iso, parse_dt

UTC = None  # re-exported indirectly through parse_dt; keeps imports explicit


@dataclass(frozen=True)
class Asset:
    symbol: str
    name: str
    exchange: str
    aliases: tuple[str, ...] = ()
    cashtags: tuple[str, ...] = ()

    @property
    def code(self) -> str:
        return self.symbol.split(".")[0]

    @property
    def market(self) -> str:
        return self.symbol.split(".")[-1]

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Asset":
        return cls(
            symbol=str(raw["symbol"]),
            name=str(raw["name"]),
            exchange=str(raw["exchange"]),
            aliases=tuple(str(a) for a in raw.get("aliases", ())),
            cashtags=tuple(str(c) for c in raw.get("cashtags", ())),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "name": self.name,
            "exchange": self.exchange,
            "aliases": list(self.aliases),
            "cashtags": list(self.cashtags),
        }


@dataclass
class Post:
    source: str
    post_id: str
    asset: str
    created_at: datetime
    text: str
    likes: int = 0
    dislikes: int = 0
    replies: int = 0
    views: int = 0
    followers: int = 0
    author: str = ""
    url: str = ""
    score: float | None = None
    label: str = ""
    confidence: float = 0.0
    method: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "post_id": self.post_id,
            "asset": self.asset,
            "created_at": iso(self.created_at),
            "text": self.text,
            "likes": self.likes,
            "dislikes": self.dislikes,
            "replies": self.replies,
            "views": self.views,
            "followers": self.followers,
            "author": self.author,
            "url": self.url,
            "score": self.score,
            "label": self.label,
            "confidence": self.confidence,
            "method": self.method,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Post":
        return cls(
            source=str(raw.get("source", "")),
            post_id=str(raw.get("post_id", "")),
            asset=str(raw.get("asset", "")),
            created_at=parse_dt(raw["created_at"]),
            text=str(raw.get("text", "")),
            likes=int(raw.get("likes", 0) or 0),
            dislikes=int(raw.get("dislikes", 0) or 0),
            replies=int(raw.get("replies", 0) or 0),
            views=int(raw.get("views", 0) or 0),
            followers=int(raw.get("followers", 0) or 0),
            author=str(raw.get("author", "")),
            url=str(raw.get("url", "")),
            score=raw.get("score"),
            label=str(raw.get("label", "")),
            confidence=float(raw.get("confidence", 0.0) or 0.0),
            method=str(raw.get("method", "")),
        )


@dataclass
class News:
    asset: str
    published_at: datetime
    title: str
    text: str
    url: str
    source: str = "exa"
    score: float | None = None
    label: str = ""
    confidence: float = 0.0
    method: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset": self.asset,
            "published_at": iso(self.published_at),
            "title": self.title,
            "text": self.text,
            "url": self.url,
            "source": self.source,
            "score": self.score,
            "label": self.label,
            "confidence": self.confidence,
            "method": self.method,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "News":
        return cls(
            asset=str(raw.get("asset", "")),
            published_at=parse_dt(raw["published_at"]),
            title=str(raw.get("title", "")),
            text=str(raw.get("text", "")),
            url=str(raw.get("url", "")),
            source=str(raw.get("source", "exa")),
            score=raw.get("score"),
            label=str(raw.get("label", "")),
            confidence=float(raw.get("confidence", 0.0) or 0.0),
            method=str(raw.get("method", "")),
        )


@dataclass
class Bar:
    symbol: str
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "ts": iso(self.ts),
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Bar":
        return cls(
            symbol=str(raw["symbol"]),
            ts=parse_dt(raw["ts"]),
            open=float(raw["open"]),
            high=float(raw["high"]),
            low=float(raw["low"]),
            close=float(raw["close"]),
            volume=float(raw.get("volume", 0.0) or 0.0),
        )


@dataclass
class Scored:
    score: float
    label: str
    confidence: float
    method: str = "lexicon"

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "label": self.label,
            "confidence": self.confidence,
            "method": self.method,
        }


@dataclass
class FeatureRow:
    symbol: str
    exchange: str
    ts: datetime
    x: list[float]
    target_ret: float | None
    close: float
    next_close: float | None = None
    mentions: int = 0
    features: dict[str, float] = field(default_factory=dict)

    @property
    def target_dir(self) -> int | None:
        if self.target_ret is None:
            return None
        return 1 if self.target_ret > 0 else 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "exchange": self.exchange,
            "ts": iso(self.ts),
            "x": self.x,
            "target_ret": self.target_ret,
            "close": self.close,
            "next_close": self.next_close,
            "mentions": self.mentions,
            "features": self.features,
        }
