"""Free public-source ingestion. No keys, no paid actors.

Verified live from the build host on 2026-12-14:

LIHKG      GET /api_v2/thread/search?q=<term>&page=1&count=30&type=thread
           GET /api_v2/thread/<id>/page/1?order=reply_time
           Needs the `_cfuvid` cookie set by a homepage warm-up. Search is
           rate-limited; the client paces calls and degrades to search-row
           titles when the detail endpoint answers 429.

Naver      GET m.stock.naver.com/front-api/discussion/list
           ?itemCode=<code>&pageSize=<n>&discussionType=domesticStock&offset=<n>
           Offset paging: first call uses -9223372036854775807, later calls
           use result.lastOffset. `writtenAt` is KST without an offset.

Telegram   GET t.me/s/<channel>            (latest 20 messages)
           GET t.me/s/<channel>?before=<id> (next 20, walking backwards)
           Public preview pages only. No account, no API key.

News       GET feeds.finance.yahoo.com/rss/2.0/headline?s=<symbol>
           GET news.google.com/rss/search?q=<query> (fallback)
           RFC-822 dates; description carries the standfirst.

Prices     GET query2.finance.yahoo.com/v8/finance/chart/<symbol>
           query1 is the fallback host.

Every fetch is cached by day. A cache hit makes the run reproducible without
touching the network.
"""

from __future__ import annotations

import ast
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Iterable

from ..config import Config
from ..models import Asset
from ..util import LOG, cache_json, http_json, iso, parse_dt

UTC = timezone.utc
KST = timezone(timedelta(hours=9))
HKT = timezone(timedelta(hours=8))

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121 Mobile Safari/537.36"
)

LIHKG_BASE = "https://lihkg.com"
NAVER_DISCUSSION = "https://m.stock.naver.com/front-api/discussion/list"
TELEGRAM_PREVIEW = "https://t.me/s/{channel}"
YAHOO_RSS = "https://feeds.finance.yahoo.com/rss/2.0/headline"
GOOGLE_RSS = "https://news.google.com/rss/search"

# LIHKG answers search without `sort`; adding it returns zero rows.
_LIHKG_OPENER: urllib.request.OpenerDirector | None = None
_LIHKG_LAST_CALL = 0.0
_LIHKG_BLOCKED_UNTIL = 0.0


# ---------------------------------------------------------------------------
# small parsing helpers


def _clean_html(value: str) -> str:
    text = re.sub(r"(?i)<br\s*/?>", "\n", value or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"[ \t]+", " ", text).strip()


def _human_int(value: Any) -> int:
    """`1.2K`, `3.4M`, `12 345` and plain digits all become ints."""
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    raw = str(value).strip().replace("\xa0", " ").replace(",", "")
    raw = re.sub(r"(?<=\d)\s+(?=\d)", "", raw)
    match = re.search(r"(-?\d+(?:\.\d+)?)\s*([KMB]?)", raw, re.IGNORECASE)
    if not match:
        return 0
    number = float(match.group(1))
    scale = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[match.group(2).upper()]
    return int(number * scale)


def _as_kst(value: Any) -> datetime | None:
    """Naver sends `2026-12-14T22:06:45` in KST with no offset."""
    if value in (None, ""):
        return None
    raw = str(value).strip()
    if raw.endswith("Z") or re.search(r"[+-]\d{2}:?\d{2}$", raw):
        return parse_dt(raw)
    return parse_dt(raw + "+09:00")


def _as_rfc822(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _cutoff(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=max(1, days))


# ---------------------------------------------------------------------------
# LIHKG


def _lihkg_opener() -> urllib.request.OpenerDirector:
    global _LIHKG_OPENER
    if _LIHKG_OPENER is None:
        import http.cookiejar

        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        request = urllib.request.Request(
            LIHKG_BASE + "/",
            headers={
                "User-Agent": BROWSER_UA,
                "Accept-Language": "zh-HK,zh;q=0.9,en;q=0.8",
            },
        )
        try:
            opener.open(request, timeout=20).read(256)
        except (urllib.error.URLError, OSError) as exc:
            LOG.warning("lihkg warm-up failed: %s", exc)
        _LIHKG_OPENER = opener
    return _LIHKG_OPENER


def _lihkg_get(path: str, *, gap: float = 20.0, retries: int = 1) -> Any:
    global _LIHKG_LAST_CALL, _LIHKG_BLOCKED_UNTIL
    remaining = _LIHKG_BLOCKED_UNTIL - time.monotonic()
    if remaining > 0:
        if remaining > 180:
            raise RuntimeError("lihkg cooldown after 429")
        LOG.info("lihkg cooling down %.0fs", remaining)
        time.sleep(remaining)
    wait = gap - (time.monotonic() - _LIHKG_LAST_CALL)
    if wait > 0:
        time.sleep(wait)
    headers = {
        "User-Agent": BROWSER_UA,
        "Referer": LIHKG_BASE + "/",
        "Origin": LIHKG_BASE,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-HK,zh;q=0.9,en;q=0.8",
    }
    request = urllib.request.Request(LIHKG_BASE + path, headers=headers)
    for attempt in range(retries + 1):
        try:
            with _lihkg_opener().open(request, timeout=30) as response:
                _LIHKG_LAST_CALL = time.monotonic()
                raw = response.read().decode("utf-8", "replace")
                return json.loads(raw) if raw.strip() else None
        except urllib.error.HTTPError as exc:
            _LIHKG_LAST_CALL = time.monotonic()
            if exc.code == 429:
                _LIHKG_BLOCKED_UNTIL = time.monotonic() + 60.0
                if attempt < retries:
                    LOG.info("lihkg 429, cooling down 60s before one retry")
                    time.sleep(60.0)
                    continue
                raise RuntimeError("lihkg rate limited (429)") from exc
            if exc.code in (500, 502, 503, 504) and attempt < retries:
                time.sleep(4.0 * (attempt + 1))
                continue
            raise RuntimeError(f"lihkg HTTP {exc.code} for {path}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            _LIHKG_LAST_CALL = time.monotonic()
            if attempt < retries:
                time.sleep(3.0 * (attempt + 1))
                continue
            raise RuntimeError(f"lihkg network failure: {exc}") from exc
    raise RuntimeError("lihkg unreachable")


# LIHKG's keyword index still answers with 2017-2018 mega-threads; the finance
# category listing is the live surface. Threads are kept only when their title
# or body reads like market talk, which drops substring accidents such as
# "赴美團聚" matching 美團.
_FINANCE_TERMS: tuple[str, ...] = (
    "股", "價", "价", "升", "跌", "市", "買", "买", "賣", "卖", "倉", "仓",
    "牛", "熊", "沽", "撈", "捞", "賺", "赚", "蝕", "蚀", "盈", "息",
    "ipo", "上市", "業績", "业绩", "財報", "财报", "目標", "目标",
    "投資", "投资", "基金", "恆指", "恒指", "港股", "美股", "期指",
    "成交", "收市", "開市", "开市", "漲", "涨", "反彈", "反弹",
    "板塊", "板块", "藍籌", "蓝筹", "國指", "国指", "納指", "纳指",
    "道指", "標普", "标普", "破頂", "破顶", "回調", "回调",
)


def lihkg_is_financial(text: str) -> bool:
    low = (text or "").lower()
    return any(term in low for term in _FINANCE_TERMS)



def lihkg_keywords(config: Config) -> list[str]:
    """One query per HK asset: native alias first, then the English name."""
    assets = config.assets_for("HKEX")
    limit = int(config.sources.get("free", {}).get("lihkg", {}).get("keywordsPerAsset", 1))
    keywords: list[str] = []
    seen: set[str] = set()
    for asset in assets:
        native = [alias for alias in asset.aliases if alias and not alias.isascii()]
        ordered = native + [asset.name] + [alias for alias in asset.aliases if alias and alias.isascii()]
        picked = 0
        for term in ordered:
            term = term.strip()
            if len(term) < 2 or term.isdigit():
                continue
            key = term.casefold()
            if key in seen:
                continue
            seen.add(key)
            keywords.append(term)
            picked += 1
            if picked >= limit:
                break
    return keywords


def parse_lihkg_search(payload: dict) -> list[dict]:
    response = (payload or {}).get("response") or {}
    items = response.get("items") or []
    return [row for row in items if isinstance(row, dict)]


def _lihkg_stamp(row: dict) -> datetime | None:
    for key in ("last_reply_time", "create_time", "post_time"):
        if row.get(key) in (None, ""):
            continue
        try:
            return parse_dt(row[key])
        except (TypeError, ValueError):
            continue
    return None


def _lihkg_thread_row(tid: Any, row: dict, detail: dict | None) -> dict:
    thread = (detail or {}).get("thread") or {}
    first = (detail or {}).get("first_post") or {}
    title = _clean_html(str(thread.get("title") or row.get("title") or ""))
    body = _clean_html(str(first.get("content") or ""))
    replies: list[str] = []
    for reply in ((detail or {}).get("items") or [])[:12]:
        if not isinstance(reply, dict):
            continue
        msg = _clean_html(str(reply.get("msg") or reply.get("content") or ""))
        if msg:
            replies.append(msg)
    text = "\n".join(part for part in [title, body, *replies] if part).strip()[:4000]
    # A mega-thread bumped today is today's signal, not its 2024 creation date.
    stamp = (
        row.get("last_reply_time")
        or first.get("post_time")
        or thread.get("create_time")
        or row.get("create_time")
    )
    return {
        "thread_id": tid,
        "own_text": text,
        "created_at": stamp,
        "like_count": first.get("like_count", row.get("like_count", 0)),
        "dislike_count": first.get("dislike_count", row.get("dislike_count", 0)),
        "reply_count": thread.get("no_of_reply", row.get("no_of_reply", 0)),
        "author": first.get("user_nickname") or row.get("user_nickname") or "",
        "thread_url": f"{LIHKG_BASE}/thread/{tid}",
        "_detail": bool(detail),
    }


def _lihkg_rank(row: dict, aliases: tuple[str, ...]) -> float:
    title = str(row.get("title") or "").lower()
    score = 0.0
    if any(alias and alias.lower() in title for alias in aliases):
        score += 100.0
    if lihkg_is_financial(title):
        score += 10.0
    score += min(int(row.get("no_of_reply") or 0), 1000) / 100.0
    return score


def fetch_lihkg(
    config: Config,
    *,
    days: int = 10,
    cache_dir: Path | None = None,
) -> list[dict]:
    """Live finance-category scan.

    LIHKG's keyword index is stale and its API throttles hard; the category
    listing is the live surface. One listing page plus a handful of details,
    spaced by `gapSeconds`. A 429 stops the lane for this run, not the build.
    """
    cfg = config.sources.get("free", {}).get("lihkg", {})
    max_threads = int(cfg.get("maxThreads", 6))
    max_pages = int(cfg.get("maxPages", 2))
    page_size = int(cfg.get("pageSize", 30))
    gap = float(cfg.get("gapSeconds", 20))
    day = datetime.now(UTC).strftime("%Y-%m-%d")

    aliases = tuple(
        alias
        for asset in config.assets_for("HKEX")
        for alias in asset.aliases
        if alias and not alias.isdigit()
    )

    candidates: dict[str, dict] = {}
    for page in range(1, max_pages + 1):
        path = "/api_v2/thread/category?" + urllib.parse.urlencode(
            {"cat_id": 15, "page": page, "count": page_size, "type": "now"}
        )
        try:
            if cache_dir is not None:
                key = f"free:lihkg:category:{day}:{page}"
                payload = cache_json(cache_dir, key, lambda p=path: _lihkg_get(p, gap=gap))
            else:
                payload = _lihkg_get(path, gap=gap)
        except Exception as exc:  # noqa: BLE001 - rate limit must not kill the run
            LOG.warning("lihkg category page %d unavailable: %s", page, exc)
            break
        items = ((payload or {}).get("response") or {}).get("items") or []
        for row in items:
            if not isinstance(row, dict):
                continue
            tid = str(row.get("thread_id") or "")
            if tid and tid not in candidates:
                candidates[tid] = row
        LOG.info("lihkg category page %d -> %d threads", page, len(items))
        if not items:
            break

    ranked = sorted(
        candidates.values(), key=lambda row: _lihkg_rank(row, aliases), reverse=True
    )[:max_threads]
    rows: list[dict] = []
    for row in ranked:
        title = str(row.get("title") or "")
        if not (lihkg_is_financial(title) or any(a.lower() in title.lower() for a in aliases)):
            continue
        tid = row.get("thread_id")
        path = f"/api_v2/thread/{tid}/page/1?order=reply_time"
        detail = None
        try:
            if cache_dir is not None:
                key = f"free:lihkg:thread:{day}:{tid}"
                detail = cache_json(cache_dir, key, lambda p=path: _lihkg_get(p, gap=gap))
            else:
                detail = _lihkg_get(path, gap=gap)
        except Exception as exc:  # noqa: BLE001 - title-only row is still usable
            LOG.info("lihkg detail skipped for %s: %s", tid, exc)
        candidate = _lihkg_thread_row(tid, row, detail if isinstance(detail, dict) else None)
        if not lihkg_is_financial(candidate["own_text"]):
            LOG.info("lihkg skip %s: not market talk", tid)
            continue
        rows.append(candidate)

    LOG.info("lihkg: %d threads kept from %d candidates", len(rows), len(candidates))
    return rows



# ---------------------------------------------------------------------------
# Naver Finance discussions


def _naver_writer(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("nickname") or "")
    raw = str(value or "")
    match = re.search(r"['\"]nickname['\"]\s*:\s*['\"]([^'\"]*)", raw)
    if match:
        return match.group(1)
    try:
        parsed = ast.literal_eval(raw)
        if isinstance(parsed, dict):
            return str(parsed.get("nickname") or "")
    except (ValueError, SyntaxError):
        pass
    return ""


def parse_naver_page(payload: dict, code: str, name: str = "") -> tuple[list[dict], Any]:
    result = (payload or {}).get("result") or {}
    posts = result.get("posts") or []
    rows: list[dict] = []
    for post in posts:
        if not isinstance(post, dict):
            continue
        title = str(post.get("title") or "").strip()
        body = _clean_html(str(post.get("contentSwReplacedButImg") or post.get("contentSwReplaced") or ""))
        text = (title + "\n" + body).strip() if title and body else (title or body)
        if len(text) < 2:
            continue
        rows.append(
            {
                "stockCode": str(post.get("itemCode") or code),
                "stockName": str(post.get("itemName") or name),
                "postId": str(post.get("id") or ""),
                "text": text,
                "writtenAt": post.get("writtenAt"),
                "author": _naver_writer(post.get("writer")),
                "views": _human_int(post.get("viewCount")),
                "likes": _human_int(post.get("recommendCount")),
                "dislikes": _human_int(post.get("notRecommendCount")),
                "url": (
                    "https://finance.naver.com/item/board_read.naver"
                    f"?code={code}&nid={post.get('id')}"
                ),
            }
        )
    return rows, result.get("lastOffset")


def _naver_page(code: str, offset: Any, page: int, page_size: int) -> dict:
    query = urllib.parse.urlencode(
        {
            "itemCode": code,
            "page": page,
            "pageSize": page_size,
            "discussionType": "domesticStock",
            "offset": offset,
        }
    )
    return http_json(
        "GET",
        f"{NAVER_DISCUSSION}?{query}",
        headers={
            "User-Agent": MOBILE_UA,
            "Accept": "application/json",
            "Accept-Language": "ko-KR,ko;q=0.9",
            "Referer": f"https://m.stock.naver.com/domestic/stock/{code}/discussion",
        },
        timeout=30,
        retries=2,
        backoff=3.0,
    )


def fetch_naver(
    config: Config,
    *,
    days: int = 10,
    cache_dir: Path | None = None,
) -> list[dict]:
    cfg = config.sources.get("free", {}).get("naver", {})
    cutoff = _cutoff(days)
    page_size = int(cfg.get("pageSize", 30))
    max_pages = int(cfg.get("maxPages", 3))
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    rows: list[dict] = []

    for asset in config.assets_for("KRX"):
        offset: Any = -9223372036854775807
        for page in range(1, max_pages + 1):
            try:
                if cache_dir is not None:
                    key = f"free:naver:{day}:{asset.code}:{page}:{offset}"
                    payload = cache_json(
                        cache_dir, key, lambda a=asset, o=offset, p=page: _naver_page(a.code, o, p, page_size)
                    )
                else:
                    payload = _naver_page(asset.code, offset, page, page_size)
            except Exception as exc:  # noqa: BLE001 - one stock must not kill the run
                LOG.warning("naver discussion failed for %s page %d: %s", asset.code, page, exc)
                break

            page_rows, last_offset = parse_naver_page(payload or {}, asset.code, asset.name)
            fresh = 0
            for row in page_rows:
                stamp = _as_kst(row.get("writtenAt"))
                if stamp is None:
                    continue
                row["writtenAt"] = iso(stamp)
                if stamp < cutoff:
                    continue
                rows.append(row)
                fresh += 1
            LOG.info("naver %-8s page %d -> %d fresh posts", asset.code, page, fresh)
            if not page_rows or fresh == 0 or last_offset in (None, offset):
                break
            offset = last_offset
            time.sleep(0.6)

    LOG.info("naver: %d posts over %d assets", len(rows), len(config.assets_for("KRX")))
    return rows


# ---------------------------------------------------------------------------
# Telegram public channel previews

_TG_BLOCK = re.compile(r'class="tgme_widget_message_wrap', re.S)
_TG_POST = re.compile(r'data-post="([^"/]+)/(\d+)"')
_TG_TIME = re.compile(r'<time datetime="([^"]+)"')
_TG_TEXT = re.compile(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', re.S)
_TG_VIEWS = re.compile(r'tgme_widget_message_views">([^<]+)<')
_TG_REACTION = re.compile(
    r'tgme_widget_message_reaction[^>]*>(.*?)</span>\s*</span>', re.S
)


def _telegram_reactions(block: str) -> list[dict]:
    reactions: list[dict] = []
    for chunk in re.findall(r'class="tgme_widget_message_reaction[^"]*"[^>]*>(.*?)</div>', block, re.S):
        text = _clean_html(chunk)
        emoji = re.search(r"([^\w\s\d]{1,4})", text)
        count = re.search(r"(\d[\d,\s]*[KMB]?)", text)
        if count:
            reactions.append(
                {
                    "emoji": emoji.group(1) if emoji else "",
                    "count": _human_int(count.group(1)),
                }
            )
    return reactions


def parse_telegram_page(page: str, channel: str, *, cutoff: datetime | None = None) -> list[dict]:
    if not page:
        return []
    subscribers = 0
    extra = re.search(r'class="tgme_page_extra"[^>]*>([^<]+)<', page)
    if extra:
        subscribers = _human_int(extra.group(1))
    display = channel
    title = re.search(r'<meta property="og:title" content="([^"]*)"', page)
    if title:
        display = html.unescape(title.group(1)).strip() or channel

    rows: list[dict] = []
    for block in _TG_BLOCK.split(page)[1:]:
        post = _TG_POST.search(block)
        stamp = _TG_TIME.search(block)
        if not post or not stamp:
            continue
        body = _TG_TEXT.search(block)
        text = _clean_html(body.group(1)) if body else ""
        if len(text) < 2:
            continue
        try:
            created = parse_dt(stamp.group(1))
        except (TypeError, ValueError):
            continue
        if cutoff is not None and created < cutoff:
            continue
        views = _TG_VIEWS.search(block)
        rows.append(
            {
                "message_id": f"{post.group(1)}/{post.group(2)}",
                "text": text,
                "date": iso(created),
                "channel": display,
                "username": post.group(1),
                "views": _human_int(views.group(1)) if views else 0,
                "reactions": _telegram_reactions(block),
                "forwards": 0,
                "subscribers": subscribers,
                "url": f"https://t.me/{post.group(1)}/{post.group(2)}",
            }
        )
    return rows


def _telegram_page(channel: str, before: int | None = None, query: str | None = None) -> str:
    url = TELEGRAM_PREVIEW.format(channel=channel)
    params = {}
    if before is not None:
        params["before"] = str(before)
    if query:
        params["q"] = query
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9"},
    )
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.read().decode("utf-8", "replace")
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt == 0 and isinstance(exc, urllib.error.HTTPError) and exc.code >= 500:
                time.sleep(2.0)
                continue
            break
    raise RuntimeError(f"telegram page failed for {channel}: {last_error}")


def telegram_queries(config: Config) -> dict[str, str]:
    """One search term per asset: the most specific short English alias."""
    queries: dict[str, str] = {}
    for asset in config.assets:
        ascii_aliases = [
            alias
            for alias in asset.aliases
            if alias.isascii() and not alias.isdigit() and len(alias) >= 3
        ]
        longer = [alias for alias in ascii_aliases if len(alias) >= 6]
        pool = longer or ascii_aliases
        queries[asset.symbol] = min(pool, key=len) if pool else asset.name
    return queries


def fetch_telegram(
    config: Config,
    *,
    days: int = 10,
    cache_dir: Path | None = None,
) -> list[dict]:
    """Per-channel keyword search on public previews.

    `t.me/s/<channel>?q=<term>` is the free equivalent of Telegram keyword
    search: no account, no key, results carry real dates. One query per asset
    per channel, deduplicated by message id.
    """
    cfg = config.sources.get("free", {}).get("telegram", {})
    channels = [str(name) for name in cfg.get("channels", ["financialjuice", "scmpnews", "bloomberg"])]
    budget = float(cfg.get("timeoutSeconds", 240))
    deadline = time.monotonic() + budget
    cutoff = _cutoff(days)
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    rows: list[dict] = []
    seen: set[str] = set()
    queries = telegram_queries(config)

    for channel in channels:
        for symbol, term in queries.items():
            if time.monotonic() >= deadline:
                LOG.warning("telegram deadline reached at %s / %s", channel, term)
                return rows
            try:
                if cache_dir is not None:
                    key = f"free:telegram:q:{day}:{channel}:{term}"
                    page_html = cache_json(
                        cache_dir, key, lambda c=channel, t=term: _telegram_page(c, query=t)
                    )
                else:
                    page_html = _telegram_page(channel, query=term)
            except Exception as exc:  # noqa: BLE001 - one dead query must not kill the lane
                LOG.warning("telegram %s q=%s failed: %s", channel, term, exc)
                continue

            fresh = 0
            for row in parse_telegram_page(page_html, channel):
                stamp = parse_dt(row["date"])
                if stamp < cutoff:
                    continue
                key = f"{row['message_id']}|{row['channel']}"
                if key in seen:
                    continue
                seen.add(key)
                rows.append(row)
                fresh += 1
            LOG.info("telegram %-14s q=%-10s -> %d fresh", channel, term, fresh)
            time.sleep(0.4)

    LOG.info("telegram: %d posts over %d channels", len(rows), len(channels))
    return rows



# ---------------------------------------------------------------------------
# News RSS


def parse_rss(raw: bytes | str, asset_hint: str = "") -> list[dict]:
    if not raw:
        return []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    rows: list[dict] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        body = _clean_html(item.findtext("description") or "")
        published = _as_rfc822(item.findtext("pubDate"))
        if not title or published is None:
            continue
        rows.append(
            {
                "title": title,
                "text": body,
                "url": link,
                "publishedDate": iso(published),
                "source": (item.findtext("source") or "rss").strip(),
                "_asset_hint": asset_hint,
            }
        )
    return rows


def _fetch_rss(url: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": BROWSER_UA, "Accept": "application/rss+xml, application/xml, text/xml"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def _news_for_asset(asset: Asset, days: int) -> list[dict]:
    query = urllib.parse.urlencode(
        {"s": asset.symbol, "region": "US", "lang": "en-US"}
    )
    sources = [
        f"{YAHOO_RSS}?{query}",
        f"{GOOGLE_RSS}?{urllib.parse.urlencode({'q': f'{asset.name} stock when:{days}d', 'hl': 'en-US', 'gl': 'US', 'ceid': 'US:en'})}",
    ]
    for url in sources:
        try:
            rows = parse_rss(_fetch_rss(url), asset.symbol)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
            LOG.info("news source failed for %s: %s", asset.symbol, exc)
            rows = []
        if rows:
            return rows[:15]
        time.sleep(0.6)
    return []


def fetch_news(
    config: Config,
    *,
    days: int = 10,
    cache_dir: Path | None = None,
) -> list[dict]:
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    cfg = config.sources.get("free", {}).get("news", {})
    max_per_asset = int(cfg.get("maxPerAsset", 15))
    rows: list[dict] = []
    for asset in config.assets:
        try:
            if cache_dir is not None:
                key = f"free:news:{day}:{asset.symbol}:{days}"
                batch = cache_json(cache_dir, key, lambda a=asset: _news_for_asset(a, days))
            else:
                batch = _news_for_asset(asset, days)
        except Exception as exc:  # noqa: BLE001 - one feed must not kill the run
            LOG.warning("news failed for %s: %s", asset.symbol, exc)
            continue
        for row in batch[:max_per_asset]:
            row = dict(row)
            row["_news_source"] = "rss"
            rows.append(row)
        LOG.info("news %-10s -> %d headlines", asset.symbol, len(batch[:max_per_asset]))
        time.sleep(0.4)
    return rows


# ---------------------------------------------------------------------------
# Cost and reachability


def cost_plan(config: Config) -> tuple[float, list[dict]]:
    """The free lane prices at zero; the shape matches the old budget report."""
    free_cfg = config.sources.get("free", {})
    plan = [
        {
            "source": "lihkg",
            "endpoint": "lihkg.com/api_v2",
            "items": int(free_cfg.get("lihkg", {}).get("maxThreads", 24)),
            "estimate_usd": 0.0,
            "price_note": "public JSON endpoint, no key",
        },
        {
            "source": "naver",
            "endpoint": "m.stock.naver.com/front-api/discussion/list",
            "items": len(config.assets_for("KRX"))
            * int(free_cfg.get("naver", {}).get("maxPages", 3))
            * int(free_cfg.get("naver", {}).get("pageSize", 30)),
            "estimate_usd": 0.0,
            "price_note": "public discussion endpoint, no key",
        },
        {
            "source": "telegram",
            "endpoint": "t.me/s/<channel>",
            "items": len(free_cfg.get("telegram", {}).get("channels", []))
            * int(free_cfg.get("telegram", {}).get("maxPages", 8)),
            "estimate_usd": 0.0,
            "price_note": "public preview pages, no account",
        },
        {
            "source": "news",
            "endpoint": "feeds.finance.yahoo.com + news.google.com",
            "items": len(config.assets),
            "estimate_usd": 0.0,
            "price_note": "public RSS, no key",
        },
        {
            "source": "prices",
            "endpoint": "query2.finance.yahoo.com/v8/finance/chart",
            "items": len(config.assets),
            "estimate_usd": 0.0,
            "price_note": "public chart endpoint, no key",
        },
    ]
    return 0.0, plan


def assert_within_budget(config: Config, cap_usd: float) -> tuple[float, list[dict]]:
    total, plan = cost_plan(config)
    if cap_usd <= 0:
        raise RuntimeError("budget cap must be positive; the free lane costs $0.00")
    LOG.info("budget guard: free lane costs $%.2f (cap $%.2f)", total, cap_usd)
    return total, plan


def probe(config: Config) -> list[dict]:
    """One cheap request per lane, used by `doctor --probe`."""
    checks: list[dict] = []

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append({"source": name, "ok": ok, "detail": detail})

    try:
        request = urllib.request.Request(
            LIHKG_BASE + "/", headers={"User-Agent": BROWSER_UA}
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            record("lihkg", response.status == 200, f"homepage HTTP {response.status}")
    except Exception as exc:  # noqa: BLE001 - doctor reports
        record("lihkg", False, str(exc)[:100])

    try:
        asset = config.assets_for("KRX")[0]
        payload = _naver_page(asset.code, -9223372036854775807, 1, 1)
        posts = ((payload or {}).get("result") or {}).get("posts") or []
        record("naver", bool(posts), f"{len(posts)} post(s) for {asset.code}")
    except Exception as exc:  # noqa: BLE001 - doctor reports
        record("naver", False, str(exc)[:100])

    channel = str(
        config.sources.get("free", {}).get("telegram", {}).get("channels", ["financialjuice"])[0]
    )
    try:
        page = _telegram_page(channel, None)
        rows = parse_telegram_page(page, channel)
        record("telegram", bool(rows), f"{len(rows)} message(s) on @{channel}")
    except Exception as exc:  # noqa: BLE001 - doctor reports
        record("telegram", False, str(exc)[:100])

    try:
        asset = config.assets[0]
        rows = _news_for_asset(asset, 3)
        record("news", bool(rows), f"{len(rows)} headline(s) for {asset.symbol}")
    except Exception as exc:  # noqa: BLE001 - doctor reports
        record("news", False, str(exc)[:100])

    try:
        asset = config.assets[0]
        payload = http_json(
            "GET",
            "https://query2.finance.yahoo.com/v8/finance/chart/"
            f"{asset.symbol}?interval=60m&range=1d",
            headers={"User-Agent": BROWSER_UA},
            timeout=30,
            retries=1,
        )
        results = ((payload or {}).get("chart") or {}).get("result") or []
        record("prices", bool(results), f"{len(results)} chart result(s) for {asset.symbol}")
    except Exception as exc:  # noqa: BLE001 - doctor reports
        record("prices", False, str(exc)[:100])

    return checks
