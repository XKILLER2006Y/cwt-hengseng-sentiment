"""Deterministic synthetic market used by the offline demo and the test suite.

The generator plants a real, weak signal: sentiment at bar *t* predicts the
return from *t* to *t+1*. That gives the model something honest to find and
lets the walk-forward validation be tested without any paid API.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ..models import Asset, Bar

UTC = timezone.utc

_START = datetime(2026, 11, 30, 1, 30, tzinfo=UTC)  # Monday, HK open in UTC
_BARS_PER_DAY = 6


@dataclass
class SyntheticData:
    lihkg: list[dict]
    naver: list[dict]
    telegram: list[dict]
    exa: list[dict]
    bars: list[Bar]


def _business_days(count: int) -> list[datetime]:
    days: list[datetime] = []
    cursor = _START
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def _cjk_alias(asset: Asset) -> str:
    for alias in asset.aliases:
        if any("\u4e00" <= ch <= "\u9fff" for ch in alias):
            return alias
    return asset.name


def _hangul_alias(asset: Asset) -> str:
    for alias in asset.aliases:
        if any("\uac00" <= ch <= "\ud7a3" for ch in alias):
            return alias
    return asset.name


def _english_alias(asset: Asset) -> str:
    for alias in asset.aliases:
        if alias.isascii():
            return alias
    return asset.name


def _zh_text(asset: Asset, score: float, rng: random.Random) -> str:
    alias = _cjk_alias(asset)
    if score > 0.55:
        body = f"{alias}今日強勢突破阻力，成交配合，大行上調目標價，繼續看好。"
    elif score > 0.1:
        body = f"{alias}午後反彈，短線氣氛好轉，可以留意。"
    elif score > -0.1:
        body = f"{alias}今日觀望，等成交量再決定。"
    elif score > -0.55:
        body = f"{alias}午後走弱，短線有回調壓力。"
    else:
        body = f"{alias}今日暴跌，利空消息拖累，大行下調目標價，風險上升。"
    if rng.random() < 0.25:
        body = f"${asset.code} {body}"
    return body


def _ko_text(asset: Asset, score: float, rng: random.Random) -> str:
    alias = _hangul_alias(asset)
    if score > 0.55:
        body = f"{alias} 오늘 상승세가 강하다. 대형 호재와 목표가 상향에 매수세가 붙었다."
    elif score > 0.1:
        body = f"{alias} 반등 흐름, 실적 개선 기대감이 있다."
    elif score > -0.1:
        body = f"{alias} 오늘 관망 중, 거래량을 기다린다."
    elif score > -0.55:
        body = f"{alias} 약세 흐름, 차익 실현 매물이 나온다."
    else:
        body = f"{alias} 급락했다. 악재와 목표가 하향으로 투자 심리가 얼어붙었다."
    if rng.random() < 0.25:
        body = f"${asset.code} {body}"
    return body


def _en_text(asset: Asset, score: float, rng: random.Random) -> str:
    alias = _english_alias(asset)
    if score > 0.55:
        body = f"{alias} breakout above resistance on strong volume. Analysts upgrade, buyers accumulate."
    elif score > 0.1:
        body = f"{alias} gains after a positive session, upside remains."
    elif score > -0.1:
        body = f"Watching {alias} today, waiting for volume."
    elif score > -0.55:
        body = f"{alias} drops, weak momentum, some profit taking."
    else:
        body = f"{alias} plunges on a downgrade and fraud probe, losses deepen."
    if rng.random() < 0.25:
        body = f"${asset.code} {body}"
    return body


def _post_text(asset: Asset, score: float, rng: random.Random) -> str:
    if asset.exchange == "KRX":
        return _ko_text(asset, score, rng) if rng.random() < 0.8 else _en_text(asset, score, rng)
    return _zh_text(asset, score, rng) if rng.random() < 0.75 else _en_text(asset, score, rng)


def _news_text(asset: Asset, score: float, rng: random.Random) -> tuple[str, str]:
    if asset.exchange == "KRX":
        if score >= 0:
            title = f"{asset.name}, 실적 개선 기대에 상승"
            body = f"{asset.name} 관련 긍정적 뉴스가 나왔다. 목표가 상향과 매수 의견이 이어졌다."
        else:
            title = f"{asset.name}, 악재에 약세"
            body = f"{asset.name}에 대한 우려가 커졌다. 목표가 하향과 매도 의견이 나왔다."
    else:
        if score >= 0:
            title = f"{asset.name} 突破阻力，大行上調目標價"
            body = f"{asset.name} 獲利好因素帶動，分析師看好後市，目標價上調。"
        else:
            title = f"{asset.name} 受壓回落，市場憂慮升溫"
            body = f"{asset.name} 面對利空消息，分析師下調目標價，短線風險上升。"
    if rng.random() < 0.3:
        body = f"{body} ${asset.code}"
    return title, body


def generate(assets: list[Asset], *, seed: int = 7, days: int = 10, bars_per_day: int = _BARS_PER_DAY) -> SyntheticData:
    rng = random.Random(seed)
    days_list = _business_days(days)
    lihkg: list[dict] = []
    naver: list[dict] = []
    telegram: list[dict] = []
    exa: list[dict] = []
    bars: list[Bar] = []

    for asset_index, asset in enumerate(assets):
        latent = rng.gauss(0.0, 1.0)
        price = 100.0 + asset_index * 10.0
        previous_close = price

        for day_index, day_start in enumerate(days_list):
            for bar_index in range(bars_per_day):
                bar_start = day_start + timedelta(hours=bar_index)
                latent = 0.55 * latent + math.sqrt(1 - 0.55 ** 2) * rng.gauss(0.0, 1.0)

                # Return for THIS bar was driven by LAST bar's sentiment.
                if day_index == 0 and bar_index == 0:
                    ret = 0.0
                else:
                    ret = 0.0030 * prev_latent + rng.gauss(0.0, 0.0060)
                open_price = previous_close
                close_price = open_price * (1.0 + ret)
                high = max(open_price, close_price) * (1.0 + abs(rng.gauss(0.0, 0.0015)))
                low = min(open_price, close_price) * (1.0 - abs(rng.gauss(0.0, 0.0015)))
                volume = max(1.0, rng.lognormvariate(9.0, 0.35))
                bars.append(
                    Bar(
                        symbol=asset.symbol,
                        ts=bar_start,
                        open=round(open_price, 4),
                        high=round(high, 4),
                        low=round(low, 4),
                        close=round(close_price, 4),
                        volume=round(volume, 2),
                    )
                )
                previous_close = close_price

                # Social chatter inside this bar carries this bar's sentiment.
                post_count = 3 + rng.randrange(0, 4)
                for post_index in range(post_count):
                    score = max(-2.5, min(2.5, latent + rng.gauss(0.0, 0.65)))
                    text = _post_text(asset, score, rng)
                    created = bar_start + timedelta(minutes=rng.randrange(0, 59), seconds=rng.randrange(0, 59))
                    if asset.exchange == "HKEX":
                        likes = int(rng.lognormvariate(2.2, 0.8))
                        lihkg.append(
                            {
                                "thread_id": f"L{asset.code}-{day_index}-{bar_index}-{post_index}",
                                "title": text[:36],
                                "content": text,
                                "own_text": text,
                                "created_at": created.isoformat(),
                                "author": f"hk_user_{rng.randrange(10000, 99999)}",
                                "like_count": likes,
                                "dislike_count": int(rng.lognormvariate(0.8, 0.7)),
                                "reply_count": int(rng.lognormvariate(1.2, 0.7)),
                                "thread_url": f"https://lihkg.com/thread/{asset.code}{day_index}{bar_index}{post_index}",
                            }
                        )
                    else:
                        naver.append(
                            {
                                "stockCode": asset.code,
                                "stockName": asset.name,
                                "postId": f"N{asset.code}-{day_index}-{bar_index}-{post_index}",
                                "title": text[:36],
                                "text": text,
                                "writtenAt": created.isoformat(),
                                "author": f"kr_user_{rng.randrange(10000, 99999)}",
                                "isHolderVerified": rng.random() < 0.3,
                                "views": int(rng.lognormvariate(5.0, 0.9)),
                                "likes": int(rng.lognormvariate(1.8, 0.8)),
                                "dislikes": int(rng.lognormvariate(0.6, 0.6)),
                                "url": f"https://m.stock.naver.com/discussion/{asset.code}/{day_index}{bar_index}{post_index}",
                            }
                        )

                # A second social source on both exchanges: Telegram channels.
                for post_index in range(1 + rng.randrange(0, 2)):
                    score = max(-2.5, min(2.5, latent + rng.gauss(0.0, 0.8)))
                    text = _post_text(asset, score, rng)
                    created = bar_start + timedelta(minutes=rng.randrange(0, 59), seconds=rng.randrange(0, 59))
                    telegram.append(
                        {
                            "message_id": f"T{asset.code}-{day_index}-{bar_index}-{post_index}",
                            "text": text,
                            "date": created.isoformat(),
                            "channel": f"stock_chatter_{rng.randrange(100, 999)}",
                            "views": int(rng.lognormvariate(6.0, 0.7)),
                            "reactions": [{"emoji": "👍", "count": int(rng.lognormvariate(1.5, 0.8))}],
                            "forwards": int(rng.lognormvariate(1.4, 0.8)),
                            "subscribers": int(rng.lognormvariate(9.5, 0.6)),
                            "url": f"https://t.me/stock_chatter/{asset.code}{day_index}{bar_index}{post_index}",
                        }
                    )

                # Occasional news item, correlated with the same latent.
                if rng.random() < 0.32:
                    news_score = max(-2.0, min(2.0, 0.6 * latent + rng.gauss(0.0, 0.6)))
                    title, body = _news_text(asset, news_score, rng)
                    published = bar_start + timedelta(minutes=rng.randrange(0, 59))
                    exa.append(
                        {
                            "title": title,
                            "url": f"https://news.example/{asset.code}/{day_index}-{bar_index}",
                            "publishedDate": published.isoformat(),
                            "text": body,
                            "author": "Wire",
                            "_asset_hint": asset.symbol,
                        }
                    )

                prev_latent = latent

    return SyntheticData(lihkg=lihkg, naver=naver, telegram=telegram, exa=exa, bars=bars)
