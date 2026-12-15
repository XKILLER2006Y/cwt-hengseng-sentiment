"""Deterministic test suite for the HengSeng sentiment agent."""

from __future__ import annotations

import os
import random
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from hengagent.cli import main as cli_main
from hengagent.config import load_config
from hengagent.daily import build_daily_rows, evaluate_daily
from hengagent.features import FEATURE_NAMES, SOCIAL_SOURCES, build_features, support_resistance
from hengagent.ingest import free, prices, synthetic
from hengagent.model import Ridge, spearman
from hengagent.models import Bar, Post
from hengagent.normalize import (
    AliasIndex,
    dedupe_news,
    dedupe_posts,
    normalize_exa,
    normalize_lihkg,
    normalize_naver,
    normalize_telegram,
)
from hengagent.pipeline import run_pipeline
from hengagent.report import render_report
from hengagent.sentiment import LexiconScorer, lexicon_score, score_news, score_posts
from hengagent.util import parse_dt, read_json
from hengagent.validation import walk_forward

UTC = timezone.utc


def _scored_bundle(config, days: int):
    data = synthetic.generate(config.assets, seed=config.seed, days=days)
    index = AliasIndex(config.assets)
    posts = (
        normalize_lihkg(data.lihkg, index)
        + normalize_naver(data.naver, config, index)
        + normalize_telegram(data.telegram, config, index)
    )
    news = normalize_exa(data.exa, config, index)
    posts = dedupe_posts(posts)
    news = dedupe_news(news)
    scorer = LexiconScorer()
    score_posts(posts, scorer)
    score_news(news, scorer)
    return posts, news, data.bars


class TestTimeParsing(unittest.TestCase):
    def test_iso_z(self):
        self.assertEqual(parse_dt("2026-01-05T09:30:00Z"), datetime(2026, 1, 5, 9, 30, tzinfo=UTC))

    def test_offset(self):
        parsed = parse_dt("2026-01-05T17:30:00+08:00")
        self.assertEqual(parsed, datetime(2026, 1, 5, 9, 30, tzinfo=UTC))

    def test_naive_is_utc(self):
        self.assertEqual(parse_dt("2026-01-05 09:30:00"), datetime(2026, 1, 5, 9, 30, tzinfo=UTC))

    def test_epoch(self):
        self.assertEqual(parse_dt(0), datetime(1970, 1, 1, tzinfo=UTC))

    def test_epoch_string(self):
        self.assertEqual(parse_dt("1700000000"), datetime.fromtimestamp(1700000000, tz=UTC))

    def test_garbage_raises(self):
        with self.assertRaises(ValueError):
            parse_dt("not a timestamp")


class TestAliases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config()
        cls.index = AliasIndex(cls.config.assets)

    def symbols(self, text: str) -> list[str]:
        return [asset.symbol for asset in self.index.match(text)]

    def test_traditional_chinese(self):
        self.assertIn("0700.HK", self.symbols("騰訊控股今日強勢突破"))

    def test_korean(self):
        self.assertIn("005930.KS", self.symbols("삼성전자 오늘 상승"))

    def test_cashtag(self):
        self.assertIn("9988.HK", self.symbols("$9988 突破阻力"))

    def test_no_false_positive_inside_digits(self):
        self.assertEqual(self.symbols("恒指報價17000點"), [])

    def test_boundary_words(self):
        self.assertIn("035420.KS", self.symbols("NAVER 실적 개선"))
        self.assertNotIn("035420.KS", self.symbols("unnaversal"))


class TestSentiment(unittest.TestCase):
    def test_positive_chinese(self):
        result = lexicon_score("騰訊今日強勢突破，大行上調目標價，繼續看好")
        self.assertEqual(result.label, "positive")
        self.assertGreater(result.score, 0.3)

    def test_negative_korean(self):
        result = lexicon_score("삼성전자 급락, 악재와 목표가 하향")
        self.assertEqual(result.label, "negative")
        self.assertLess(result.score, -0.3)

    def test_negation_flips_english(self):
        positive = lexicon_score("strong breakout")
        negated = lexicon_score("not strong breakout")
        self.assertGreater(positive.score, 0)
        self.assertLess(negated.score, positive.score)

    def test_empty(self):
        result = lexicon_score("   ")
        self.assertEqual((result.score, result.label, result.confidence), (0.0, "neutral", 0.0))


class TestFeatures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config()
        cls.posts, cls.news, cls.bars = _scored_bundle(cls.config, days=3)

    def test_target_is_next_bar(self):
        rows = build_features(self.config.assets, self.posts, self.news, self.bars)
        by_symbol = {}
        for row in rows:
            by_symbol.setdefault(row.symbol, []).append(row)
        tencent = sorted(by_symbol["0700.HK"], key=lambda row: row.ts)
        for current, following in zip(tencent, tencent[1:]):
            if current.target_ret is None:
                continue
            expected = following.close / current.close - 1.0
            self.assertAlmostEqual(current.target_ret, expected, places=10)
            self.assertEqual(current.next_close, following.close)

    def test_future_post_does_not_change_past_row(self):
        rows_before = build_features(self.config.assets, self.posts, self.news, self.bars)
        first_ts = min(bar.ts for bar in self.bars if bar.symbol == "0700.HK")
        second_end = first_ts + timedelta(minutes=120)
        inject = Post(
            source="test",
            post_id="future-1",
            asset="0700.HK",
            created_at=first_ts + timedelta(minutes=61),
            text="騰訊控股 暴漲 突破 強勢",
            likes=100,
            score=1.0,
            label="positive",
        )
        self.assertLess(inject.created_at, second_end)
        rows_after = build_features(self.config.assets, [*self.posts, inject], self.news, self.bars)
        before = {row.symbol + row.ts.isoformat(): row for row in rows_before}
        after = {row.symbol + row.ts.isoformat(): row for row in rows_after}
        key = "0700.HK" + first_ts.isoformat()
        self.assertEqual(before[key].x, after[key].x)

    def test_pre_window_post_is_dropped(self):
        rows_before = build_features(self.config.assets, self.posts, self.news, self.bars)
        first_ts = min(bar.ts for bar in self.bars if bar.symbol == "0700.HK")
        stale = Post(
            source="test",
            post_id="stale-1",
            asset="0700.HK",
            created_at=first_ts - timedelta(days=30),
            text="騰訊控股 暴跌 利空",
            likes=50,
            score=-1.0,
            label="negative",
        )
        rows_after = build_features(self.config.assets, [*self.posts, stale], self.news, self.bars)
        key = "0700.HK" + first_ts.isoformat()
        before = {row.symbol + row.ts.isoformat(): row for row in rows_before}[key]
        after = {row.symbol + row.ts.isoformat(): row for row in rows_after}[key]
        self.assertEqual(before.x, after.x)

    def test_injected_post_changes_its_own_bar(self):
        rows_before = build_features(self.config.assets, self.posts, self.news, self.bars)
        first_ts = min(bar.ts for bar in self.bars if bar.symbol == "0700.HK")
        second_ts = first_ts + timedelta(minutes=60)
        inject = Post(
            source="test",
            post_id="future-2",
            asset="0700.HK",
            created_at=first_ts + timedelta(minutes=61),
            text="騰訊控股 暴漲 突破 強勢",
            likes=100,
            score=1.0,
            label="positive",
        )
        rows_after = build_features(self.config.assets, [*self.posts, inject], self.news, self.bars)
        key = "0700.HK" + second_ts.isoformat()
        before = {row.symbol + row.ts.isoformat(): row for row in rows_before}[key]
        after = {row.symbol + row.ts.isoformat(): row for row in rows_after}[key]
        self.assertGreater(after.features["sent_mean"], before.features["sent_mean"])

    def test_support_resistance_uses_pivot_and_swing(self):
        stamp = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)
        bars = [
            Bar("TEST", stamp, open=105.0, high=120.0, low=100.0, close=110.0),
            Bar("TEST", stamp + timedelta(minutes=60), open=110.0, high=118.0, low=102.0, close=112.0),
        ]
        levels = support_resistance(bars, lookback=12)
        self.assertLessEqual(levels["support"], 112.0)
        self.assertGreaterEqual(levels["resistance"], 112.0)
        pivot = (118.0 + 102.0 + 112.0) / 3.0
        self.assertAlmostEqual(levels["pivot"], pivot, places=3)
        self.assertAlmostEqual(levels["s1"], 2.0 * pivot - 118.0, places=3)
        self.assertAlmostEqual(levels["r1"], 2.0 * pivot - 102.0, places=3)

    def test_support_resistance_empty(self):
        self.assertEqual(
            support_resistance([]),
            {"support": 0.0, "resistance": 0.0, "pivot": 0.0, "s1": 0.0, "r1": 0.0},
        )


class TestPrices(unittest.TestCase):
    def test_chart_url_carries_interval_and_range(self):
        self.assertEqual(
            prices._chart_url("0700.HK", "60m", "10d"),
            "https://query2.finance.yahoo.com/v8/finance/chart/0700.HK?interval=60m&range=10d",
        )

    def test_parse_tolerates_short_and_null_arrays(self):
        payload = {
            "chart": {
                "result": [
                    {
                        "timestamp": [0, 3600],
                        "indicators": {
                            "quote": [
                                {
                                    "close": [1.5, 2.0],
                                    "open": [1.0],
                                    "high": [2.0, 2.5],
                                    "low": [0.5, 0.4],
                                    "volume": [10],
                                }
                            ]
                        },
                    }
                ]
            }
        }
        bars = prices._parse("TEST", payload)
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0].ts, datetime(1970, 1, 1, tzinfo=UTC))
        self.assertEqual(bars[1].open, 2.0)
        self.assertEqual(bars[1].high, 2.5)
        self.assertEqual(bars[1].low, 0.4)
        self.assertEqual(bars[1].volume, 0.0)

    def test_parse_raises_without_results(self):
        with self.assertRaises(RuntimeError):
            prices._parse("TEST", {"chart": {"result": None, "error": {"code": "Not Found"}}})


class TestValidation(unittest.TestCase):
    def test_walk_forward_embargo(self):
        config = load_config()
        posts, news, bars = _scored_bundle(config, days=3)
        rows = build_features(config.assets, posts, news, bars)
        splits = walk_forward(rows, min_train=40, embargo_bars=1, bar_minutes=60)
        self.assertTrue(splits)
        gap = timedelta(minutes=60)
        for split in splits:
            self.assertGreaterEqual(len(split.train), 40)
            latest_train = max(rows[index].ts for index in split.train)
            self.assertLessEqual(latest_train, split.test_ts - gap)
            self.assertTrue(all(rows[index].ts == split.test_ts for index in split.test))


class TestModel(unittest.TestCase):
    def test_ridge_recovers_linear_structure(self):
        rng = random.Random(11)
        X = [[rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 1)] for _ in range(240)]
        y = [2.0 * a - 1.2 * b + 0.4 * c + rng.gauss(0, 0.05) for a, b, c in X]
        model = Ridge(lam=0.05).fit(X, y)
        predictions = model.predict(X)
        self.assertGreater(spearman(predictions, y), 0.99)
        self.assertGreater(model.weights[0], 0)
        self.assertLess(model.weights[1], 0)


class TestEndToEnd(unittest.TestCase):
    def test_demo_is_deterministic_and_labelled(self):
        config = load_config()
        with tempfile.TemporaryDirectory() as tmp_a, tempfile.TemporaryDirectory() as tmp_b:
            first = run_pipeline(config, mode="demo", out_dir=Path(tmp_a), days=2)
            second = run_pipeline(config, mode="demo", out_dir=Path(tmp_b), days=2)

            self.assertGreater(first.metrics["n"], 0)
            self.assertTrue(first.report_path.exists())
            self.assertTrue(first.predictions_path.exists())
            self.assertTrue((first.report_path.parent / "tickers.csv").exists())

            html = first.report_path.read_text(encoding="utf-8")
            self.assertIn("Samar Rai", html)
            self.assertIn("samarrai2612@gmail.com", html)
            self.assertIn("DEMO — SYNTHETIC DATA", html)
            self.assertIn("badge demo", html)
            self.assertNotIn("badge live", html)

            self.assertEqual(
                read_json(first.metrics_path),
                read_json(second.metrics_path),
            )

    def test_cli_doctor(self):
        self.assertEqual(cli_main(["doctor"]), 0)

    def test_ablation_covers_three_feature_sets(self):
        config = load_config()
        with tempfile.TemporaryDirectory() as tmp:
            run_pipeline(config, mode="demo", out_dir=Path(tmp), days=2)
            metrics = read_json(Path(tmp) / "metrics.json")
        ablation = metrics.get("ablation") or {}
        self.assertEqual(set(ablation), {"price_only", "sentiment_only", "both"})
        for key in ("price_only", "sentiment_only", "both"):
            block = ablation[key]
            self.assertGreater(block["n"], 0, key)
            self.assertGreater(block["features"], 0, key)
            self.assertIn("accuracy", block["ridge"], key)
        self.assertGreater(ablation["both"]["features"], ablation["price_only"]["features"])
        self.assertEqual(
            ablation["both"]["features"], len(metrics["features"])
        )

    def test_cli_survives_a_cp1252_console(self):
        """A legacy Windows console must not turn a good run into a crash.

        Before the fix, `doctor` printed `->`-style glyphs and a cp1252 stdout
        raised UnicodeEncodeError after the work was already done.
        """
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        proc = subprocess.run(
            [sys.executable, str(ROOT / "run.py"), "doctor"],
            capture_output=True,
            text=True,
            env=env,
            timeout=180,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
        self.assertNotIn("UnicodeEncodeError", proc.stderr)
        self.assertIn("keys needed : none", proc.stdout)

    def test_report_badge_follows_mode(self):
        config = load_config()
        common = dict(posts=[], news=[], latest=[], metrics={}, daily={})
        live = render_report(config=config, mode="live", **common)
        demo = render_report(config=config, mode="demo", **common)
        self.assertIn("badge live", live)
        self.assertIn("LIVE DATA", live)
        self.assertNotIn("badge demo", live)
        self.assertIn("badge demo", demo)
        self.assertIn("DEMO — SYNTHETIC DATA", demo)
        self.assertNotIn("badge live", demo)


class TestPerSource(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config()
        cls.posts, cls.news, cls.bars = _scored_bundle(cls.config, days=3)
        cls.rows = build_features(cls.config.assets, cls.posts, cls.news, cls.bars)

    def test_every_source_has_a_feature_column(self):
        for source in SOCIAL_SOURCES:
            self.assertIn(f"sent_{source}", FEATURE_NAMES)
            self.assertIn(f"log_mentions_{source}", FEATURE_NAMES)

    def test_rows_carry_per_source_values(self):
        keys = self.rows[0].features.keys()
        for source in SOCIAL_SOURCES:
            self.assertIn(f"sent_{source}", keys)
            self.assertIn(f"log_mentions_{source}", keys)
        totals = {
            source: sum(row.features[f"n_{source}"] for row in self.rows) for source in SOCIAL_SOURCES
        }
        self.assertTrue(all(total > 0 for total in totals.values()), totals)

    def test_telegram_normalisation_maps_engagement(self):
        index = AliasIndex(self.config.assets)
        raw = [
            {
                "message_id": "tg-1",
                "text": "騰訊控股 強勢突破",
                "date": "2026-12-01T02:05:00Z",
                "channel": "hk_stocks",
                "views": 1200,
                "reactions": [{"emoji": "👍", "count": 7}, {"emoji": "🔥", "count": 3}],
                "forwards": 4,
                "subscribers": 8800,
            }
        ]
        posts = normalize_telegram(raw, self.config, index)
        self.assertEqual(len(posts), 1)
        post = posts[0]
        self.assertEqual((post.source, post.asset), ("telegram", "0700.HK"))
        self.assertEqual((post.likes, post.views, post.replies, post.followers), (10, 1200, 4, 8800))

    def test_lihkg_normalisation_maps_engagement(self):
        index = AliasIndex(self.config.assets)
        raw = [
            {
                "thread_id": "lh-9",
                "own_text": "阿里巴巴 突破阻力",
                "created_at": "2026-12-01T03:00:00+08:00",
                "like_count": 12,
                "dislike_count": 2,
                "reply_count": 31,
                "author": "hk_trader",
                "thread_url": "https://lihkg.com/thread/9",
            }
        ]
        posts = normalize_lihkg(raw, index)
        self.assertEqual(len(posts), 1)
        post = posts[0]
        self.assertEqual((post.source, post.asset), ("lihkg", "9988.HK"))
        self.assertEqual((post.likes, post.dislikes, post.replies), (12, 2, 31))
        self.assertEqual(post.created_at, datetime(2026, 11, 30, 19, 0, tzinfo=UTC))

    def test_naver_normalisation_uses_stock_code(self):
        index = AliasIndex(self.config.assets)
        raw = [
            {
                "stockCode": "005930",
                "stockName": "삼성전자",
                "postId": "nv-1",
                "text": "오늘 상승 출발",
                "writtenAt": "2026-12-01T10:00:00+09:00",
                "author": "kr_user",
                "views": 420,
                "likes": 9,
                "dislikes": 1,
                "url": "https://finance.naver.com/item/board_read.naver?nid=1",
            }
        ]
        posts = normalize_naver(raw, self.config, index)
        self.assertEqual(len(posts), 1)
        post = posts[0]
        self.assertEqual((post.source, post.asset), ("naver", "005930.KS"))
        self.assertEqual((post.likes, post.dislikes, post.views), (9, 1, 420))
        self.assertEqual(post.created_at, datetime(2026, 12, 1, 1, 0, tzinfo=UTC))


class TestDaily(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config()
        posts, news, bars = _scored_bundle(cls.config, days=10)
        rows = build_features(cls.config.assets, posts, news, bars)
        cls.daily = build_daily_rows(cls.config.assets, bars, rows)

    def test_target_is_next_session_close(self):
        by_symbol: dict[str, list] = {}
        for row in self.daily:
            by_symbol.setdefault(row.symbol, []).append(row)
        for series in by_symbol.values():
            series.sort(key=lambda item: item.day)
            for current, following in zip(series, series[1:]):
                if current.target_ret is None:
                    continue
                self.assertAlmostEqual(
                    current.target_ret, following.close / current.close - 1.0, places=10
                )

    def test_walk_forward_has_enough_training_days(self):
        result = evaluate_daily(self.daily, min_train=10)
        self.assertGreater(result["n"], 0)
        for row in result["predictions"]:
            day = datetime.fromisoformat(row["day"]).date()
            earlier = sum(
                1 for item in self.daily if item.day < day and item.target_ret is not None
            )
            self.assertGreaterEqual(earlier, 10)
        for name in ("ridge", "logistic", "majority"):
            self.assertIn(name, result["methods"])


class TestFreeSources(unittest.TestCase):
    def test_plan_is_free_and_covers_every_lane(self):
        config = load_config()
        total, plan = free.cost_plan(config)
        self.assertEqual(total, 0.0)
        self.assertEqual(
            [entry["source"] for entry in plan],
            ["lihkg", "naver", "telegram", "news", "prices"],
        )
        self.assertTrue(all(entry["estimate_usd"] == 0.0 for entry in plan))

    def test_budget_guard_accepts_a_positive_cap(self):
        total, _ = free.assert_within_budget(load_config(), 1.0)
        self.assertEqual(total, 0.0)

    def test_lihkg_keywords_are_native_script(self):
        keywords = free.lihkg_keywords(load_config())
        self.assertTrue(keywords)
        self.assertTrue(all(not term.isascii() for term in keywords), keywords)
        self.assertEqual(len(keywords), len(set(term.casefold() for term in keywords)))

    def test_lihkg_search_rows_are_kept(self):
        payload = {
            "response": {
                "items": [
                    {"thread_id": 4191840, "title": "騰訊 突破", "create_time": 1797253142},
                    {"thread_id": 4191841, "title": "美股討論區"},
                ]
            }
        }
        rows = free.parse_lihkg_search(payload)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["thread_id"], 4191840)

    def test_naver_page_maps_fields(self):
        payload = {
            "result": {
                "lastOffset": -433824909,
                "posts": [
                    {
                        "id": "433824950",
                        "itemCode": "005930",
                        "itemName": "삼성전자",
                        "title": "오늘 상승",
                        "contentSwReplaced": "삼성전자 강세<br>좋다",
                        "writtenAt": "2026-12-14T22:07:19",
                        "writer": "{'profileId': '1', 'nickname': 'kr_user'}",
                        "viewCount": "1.2K",
                        "recommendCount": 3,
                        "notRecommendCount": 1,
                    }
                ],
            }
        }
        rows, last = free.parse_naver_page(payload, "005930", "삼성전자")
        self.assertEqual(last, -433824909)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["stockCode"], row["author"]), ("005930", "kr_user"))
        self.assertEqual((row["views"], row["likes"], row["dislikes"]), (1200, 3, 1))
        self.assertIn("삼성전자 강세", row["text"])
        self.assertEqual(free._as_kst(row["writtenAt"]).hour, 13)

    def test_telegram_page_parses_messages(self):
        page = (
            '<meta property="og:title" content="Financial Juice">'
            '<div class="tgme_page_extra">12 345 subscribers</div>'
            '<div class="tgme_widget_message_wrap">'
            '<div class="tgme_widget_message" data-post="FinancialJuice/153164">'
            '<time datetime="2026-12-14T13:08:26+00:00"></time>'
            '<div class="tgme_widget_message_text js-message_text">OPEC output <b>rose</b><br>more</div>'
            '<span class="tgme_widget_message_views">1.2K</span>'
            "</div></div>"
        )
        rows = free.parse_telegram_page(page, "financialjuice")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["message_id"], "FinancialJuice/153164")
        self.assertEqual(row["channel"], "Financial Juice")
        self.assertEqual(row["views"], 1200)
        self.assertEqual(row["subscribers"], 12345)
        self.assertIn("OPEC output", row["text"])
        self.assertTrue(row["url"].endswith("/153164"))

    def test_rss_parses_rfc822_dates(self):
        raw = b"""<?xml version="1.0"?><rss version="2.0"><channel><item>
        <title>Tencent beats estimates</title>
        <link>https://example.com/a</link>
        <description>&lt;p&gt;Strong &lt;b&gt;growth&lt;/b&gt;&lt;/p&gt;</description>
        <pubDate>Mon, 14 Dec 2026 00:56:15 GMT</pubDate>
        </item></channel></rss>"""
        rows = free.parse_rss(raw, "0700.HK")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["_asset_hint"], "0700.HK")
        self.assertEqual(row["title"], "Tencent beats estimates")
        self.assertIn("Strong growth", row["text"])
        self.assertEqual(row["publishedDate"], "2026-12-14T00:56:15Z")

    def test_numeric_aliases_need_a_cashtag(self):
        index = AliasIndex(load_config().assets)
        self.assertEqual(index.match("700 injured in a blast"), [])
        self.assertEqual(index.match("3690 people attended"), [])
        self.assertEqual([a.symbol for a in index.match("$700 looks strong")], ["0700.HK"])

    def test_lihkg_finance_gate_rejects_substring_accidents(self):
        self.assertFalse(
            free.lihkg_is_financial("梁傑財遭毆打身亡！11歲兒赴美團聚才知喪父 追思會哭到雙腿發軟")
        )
        self.assertTrue(free.lihkg_is_financial("騰訊 700 目標價 400，今日升 3%"))
        self.assertTrue(free.lihkg_is_financial("美股認真討論區"))


if __name__ == "__main__":
    unittest.main()
