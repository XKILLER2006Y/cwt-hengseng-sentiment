"""Normalisation: alias matching, UTC alignment, deduplication."""

from __future__ import annotations

import re
from typing import Any, Iterable

from .config import Config
from .models import Asset, News, Post
from .util import parse_dt, sha256_text


class AliasIndex:
    """Matches asset names, tickers and cashtags in free text."""

    def __init__(self, assets: Iterable[Asset]):
        self._patterns: list[tuple[Asset, re.Pattern[str]]] = []
        for asset in assets:
            # Numeric aliases match noise ("700 injured", "3690 posts"). They are
            # only honoured as cashtags ($700), never as bare digit runs.
            alternatives = [
                self._alias_pattern(alias)
                for alias in asset.aliases
                if alias and not alias.isdigit()
            ]
            alternatives += [rf"\${re.escape(tag)}(?![A-Za-z0-9])" for tag in asset.cashtags if tag]
            if not alternatives:
                continue
            self._patterns.append((asset, re.compile("|".join(alternatives), re.IGNORECASE)))

    @staticmethod
    def _alias_pattern(alias: str) -> str:
        escaped = re.escape(alias)
        if alias.isascii():
            return rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])"
        return escaped

    def match(self, text: str) -> list[Asset]:
        if not text:
            return []
        return [asset for asset, pattern in self._patterns if pattern.search(text)]


def _safe_int(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    digits = re.sub(r"[^0-9\-]", "", str(value))
    try:
        return int(digits) if digits not in ("", "-") else 0
    except ValueError:
        return 0


def _post_id(raw_id: Any, source: str, text: str, ts: Any, asset: str) -> str:
    if raw_id not in (None, ""):
        return str(raw_id)
    digest = sha256_text(f"{text}|{ts}")[:16]
    return f"{source}:{asset}:{digest}"


def normalize_lihkg(items: Iterable[dict], index: AliasIndex) -> list[Post]:
    posts: list[Post] = []
    for item in items:
        text = str(item.get("own_text") or item.get("content") or item.get("title") or "").strip()
        if len(text) < 2:
            continue
        try:
            created = parse_dt(item.get("created_at") or item.get("createdAt") or item.get("time"))
        except (TypeError, ValueError):
            continue
        for asset in index.match(text):
            posts.append(
                Post(
                    source="lihkg",
                    post_id=_post_id(item.get("thread_id"), "lihkg", text, created, asset.symbol),
                    asset=asset.symbol,
                    created_at=created,
                    text=text,
                    likes=_safe_int(item.get("like_count")),
                    dislikes=_safe_int(item.get("dislike_count")),
                    replies=_safe_int(item.get("reply_count")),
                    author=str(item.get("author") or ""),
                    url=str(item.get("thread_url") or ""),
                )
            )
    return posts


def normalize_naver(items: Iterable[dict], config: Config, index: AliasIndex) -> list[Post]:
    posts: list[Post] = []
    code_map = config.by_code
    for item in items:
        text = str(item.get("text") or item.get("content") or item.get("title") or "").strip()
        if len(text) < 2:
            continue
        try:
            created = parse_dt(item.get("writtenAt") or item.get("created_at") or item.get("time"))
        except (TypeError, ValueError):
            continue
        code = str(item.get("stockCode") or "").strip()
        asset = code_map.get(code)
        candidates = [asset] if asset else index.match(str(item.get("stockName") or "") + " " + text)
        for matched in candidates:
            posts.append(
                Post(
                    source="naver",
                    post_id=_post_id(item.get("postId"), "naver", text, created, matched.symbol),
                    asset=matched.symbol,
                    created_at=created,
                    text=text,
                    likes=_safe_int(item.get("likes")),
                    dislikes=_safe_int(item.get("dislikes")),
                    replies=0,
                    views=_safe_int(item.get("views")),
                    followers=0,
                    author=str(item.get("author") or ""),
                    url=str(item.get("url") or ""),
                )
            )
    return posts


def _telegram_engagement(item: dict) -> tuple[int, int, int, int]:
    """Telegram field names vary by actor; accept the common shapes."""
    likes = item.get("likes")
    if likes is None:
        reactions = item.get("reactions")
        if isinstance(reactions, list):
            likes = sum(_safe_int(row.get("count") if isinstance(row, dict) else row) for row in reactions)
        elif isinstance(reactions, dict):
            likes = _safe_int(reactions.get("total") or reactions.get("count"))
        else:
            likes = reactions
    views = item.get("views") or item.get("view_count")
    forwards = item.get("forwards") or item.get("shares") or item.get("reposts")
    followers = item.get("subscribers") or item.get("channel_subscribers") or item.get("followers")
    return _safe_int(likes), _safe_int(views), _safe_int(forwards), _safe_int(followers)


def normalize_telegram(items: Iterable[dict], config: Config, index: AliasIndex) -> list[Post]:
    posts: list[Post] = []
    for item in items:
        text = str(
            item.get("text") or item.get("message") or item.get("caption") or item.get("post") or ""
        ).strip()
        if len(text) < 2:
            continue
        stamp = (
            item.get("date")
            or item.get("posted_at")
            or item.get("date_unixtime")
            or item.get("timestamp")
            or item.get("created_at")
        )
        try:
            created = parse_dt(stamp)
        except (TypeError, ValueError):
            continue
        likes, views, forwards, followers = _telegram_engagement(item)
        channel = str(
            item.get("channel") or item.get("channel_name") or item.get("username") or item.get("author") or ""
        )
        for asset in index.match(text):
            posts.append(
                Post(
                    source="telegram",
                    post_id=_post_id(
                        item.get("id") or item.get("message_id") or item.get("post_id"),
                        "telegram",
                        text,
                        created,
                        asset.symbol,
                    ),
                    asset=asset.symbol,
                    created_at=created,
                    text=text,
                    likes=likes,
                    dislikes=0,
                    replies=forwards,
                    views=views,
                    followers=followers,
                    author=channel,
                    url=str(item.get("url") or item.get("link") or item.get("post_url") or ""),
                )
            )
    return posts


def normalize_exa(items: Iterable[dict], config: Config, index: AliasIndex) -> list[News]:
    news: list[News] = []
    symbol_map = config.by_symbol
    for item in items:
        title = str(item.get("title") or "").strip()
        body = str(item.get("text") or item.get("summary") or "").strip()
        combined = (title + "\n" + body).strip()
        if len(combined) < 2:
            continue
        try:
            published = parse_dt(item.get("publishedDate") or item.get("published_at") or item.get("date"))
        except (TypeError, ValueError):
            continue
        hint = str(item.get("_asset_hint") or "")
        asset = symbol_map.get(hint)
        candidates = [asset] if asset else index.match(combined)
        for matched in candidates:
            news.append(
                News(
                    asset=matched.symbol,
                    published_at=published,
                    title=title,
                    text=body,
                    url=str(item.get("url") or ""),
                    source=str(item.get("_news_source") or "exa"),
                )
            )
    return news


def dedupe_posts(posts: Iterable[Post]) -> list[Post]:
    seen: set[tuple[str, str, str]] = set()
    kept: list[Post] = []
    for post in posts:
        key = (post.source, post.post_id, post.asset)
        if key in seen:
            continue
        seen.add(key)
        kept.append(post)
    kept.sort(key=lambda post: post.created_at)
    return kept


def dedupe_news(news: Iterable[News]) -> list[News]:
    seen: set[tuple[str, str, str]] = set()
    kept: list[News] = []
    for item in news:
        key = (item.asset, item.url, item.title)
        if key in seen:
            continue
        seen.add(key)
        kept.append(item)
    kept.sort(key=lambda item: item.published_at)
    return kept
