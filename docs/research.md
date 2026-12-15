# Research note — CWT HengSeng sentiment brief

> **Status: superseded in part.** This note records the original Apify/Exa actor
> research (read 2026-12-11, re-checked 2026-12-14). The build moved to free
> public endpoints on 2026-12-14 — LIHKG `api_v2`, Naver `front-api`, Telegram
> `t.me/s` preview search, Yahoo/Google RSS, Yahoo chart v8 — because the brief
> does not require a paid provider and the free lanes run without credentials.
> The actor sections below are kept as the cost-and-contract record; the live
> pipeline is `src/hengagent/ingest/free.py`. Where this note and `README.md`
> disagree on endpoints, the README is current.

Working notes behind the build: what the brief asks for, what each data source
returns, where the pipeline can silently lie, and which choices keep it honest.
Actor metadata and public per-event prices were read from the Apify API on
**2026-12-14** (originally on 2026-12-11; re-checked after the second source was
added). The actors were never run: the pipeline was rebuilt on free endpoints
instead, and those lanes are verified live in `manifest.json`.

Author: Samar Rai · samarrai2612@gmail.com

---

## 1. Brief → build mapping

| Brief requirement | Implementation |
|---|---|
| Two exchanges, five assets each | `config/assets.json`: HKEX (0700, 9988, 3690, 1810, 1299), KRX (005930, 000660, 035420, 035720, 373220) |
| 2 social sources per exchange | HKEX: LIHKG + Telegram. KRX: Naver Finance + Telegram. `features.py` emits `sent_<source>` and `log_mentions_<source>` for all three |
| Social posts via Apify | `ingest/apify.py`: one synchronous run per actor, bounded inputs |
| News via Exa | `ingest/exa.py`: `/search`, `category=news`, 10-day `startPublishedDate` |
| Price data | `ingest/prices.py`: Yahoo chart v8, 60-minute bars, 10-day range |
| n+1 prediction, out of sample | `model.py` + `validation.py` for next bar; `daily.py` for next trading day |
| Visual report | `report.py`: LIVE/DEMO badge, per-exchange tables, per-source mentions, inline SVG charts, S/R |
| Per-ticker output | `out/tickers.csv` and the report snapshot table |

---

## 2. Actor verification log (2026-12-14)

Checked with `GET /v2/acts/{owner~name}` and `GET /v2/store?search=...`.
All three actors are public, exist, and are priced `PAY_PER_EVENT`.

| Actor | Exists | Public | Input example read | Price read |
|---|---|---|---|---|
| `claude_code_reviewer/lihkg-scraper` | yes | yes | `{"helloWorld":123}` (generic placeholder) | start $0.005; list row $0.002; thread $0.008; reply $0.003 |
| `hgservices/naver-stock-discussion-scraper` | yes | yes | `{"stocks":["005930"],"maxResults":100}` | start $0.00005; per stock $0.002; per post not published |
| `lofomachines/telegram-keyword-search-scraper` | yes | yes | `{"mode":"keyword","keywords":["ChatGPT"],"maxResultsPerKeyword":10}` | start $0.00005; per result $0.0025 |

The LIHKG and Naver input shapes were already encoded in the pipeline and were
re-checked against the actor metadata; no field change was required. The
Telegram actor's input is confirmed by its `exampleRunInput`. Its **output**
field names are not confirmed by a run — the normaliser accepts the common
aliases (`text|message|caption`, `date|posted_at|date_unixtime`, `likes` or
`reactions`, `views|view_count`, `forwards|shares|reposts`,
`subscribers|followers`, `channel|channel_name|username`, `url|link`). This is
the one adapter whose live output shape is UNVERIFIED.

### LIHKG — `claude_code_reviewer/lihkg-scraper`

Search mode input used:

```json
{
  "mode": "search",
  "keywords": ["騰訊控股", "美團", "阿里巴巴"],
  "order": "desc_reply_time",
  "dateFrom": "10d",
  "maxItems": 30
}
```

- `maxItems` is per keyword. Hard cap 2,000.
- `dateFrom` accepts relative (`3d`, `12h`, `2w`) or absolute (`MM/DD/YY`).
- Search returns thread rows: `thread_id`, `title`, `content`, `own_text`,
  `author`, `reply_count`, `like_count`, `dislike_count`, `created_at`,
  `thread_url`. In search mode `content` can be null; the normaliser falls back
  to `own_text`, then `title`.
- Billing in search mode is about $0.002 per row plus the start event.
- `dateFrom` filters threads with recent activity, so old threads can appear;
  they are dropped at feature time if they precede the first bar.

### Naver — `hgservices/naver-stock-discussion-scraper`

```json
{
  "stocks": ["005930", "000660", "035420", "035720", "373220"],
  "dateFrom": "2026-12-01",
  "maxResults": 100
}
```

- `stocks` accepts Korean codes, tickers, names or board URLs.
- `dateFrom` is a date in Korea time (`YYYY-MM-DD`), not a relative span.
- `maxResults` is per stock, newest first; `0` means all up to 100,000.
- Expected fields: `stockCode`, `stockName`, `postId`, `title`, `text`,
  `writtenAt` (ISO `+09:00`), `author`, `isHolderVerified`, `views`, `likes`,
  `dislikes`, `url`. Attribution uses `stockCode` first, alias matching second.
- Per-post price is not exposed on the actor page. The cost plan assumes it
  equals the $0.002 per-stock charge; this is labelled as an assumption.

### Telegram — `lofomachines/telegram-keyword-search-scraper`

```json
{
  "mode": "keyword",
  "keywords": ["騰訊", "騰訊控股", "삼성전자", "SK하이닉스"],
  "maxResultsPerKeyword": 8
}
```

- Finds public Telegram posts containing the keywords; no Telegram login or
  API key required according to the actor description.
- Billing: $0.00005 start + $0.0025 per result.
- Keywords are native-script aliases only (one or two per asset, deduped).
  Searching ASCII tickers on Telegram returns noise, so numeric codes are
  excluded; `telegram_keywords()` enforces this and a test asserts it.
- Output is normalised through `normalize_telegram`, which tolerates the
  common field aliases above. Reaction lists and dicts are summed into `likes`;
  `forwards` maps to `replies`; `subscribers` maps to `followers`.
- UNVERIFIED: no run has been made, so the actual returned field set is not
  proven. A live run will fail loudly on a broken shape because posts with no
  parseable text or timestamp are dropped and the report prints per-source
  counts (a zero count is visible).

---

## 3. Market session geometry

| Exchange | Local session | UTC (winter) | 60m bars/day |
|---|---|---|---|
| HKEX | 09:30–16:00 HKT | 01:30–08:00 | 6–7 |
| KRX | 09:00–15:30 KST | 00:00–06:30 | 6–7 |

Ten calendar days of 60-minute bars yield roughly 60 bars per asset, about 600
rows across ten assets. That gives ~55 walk-forward test timestamps after the
first 40 training rows. Demonstration sample, not a research panel.

---

## 4. Targets and leakage controls

### Next bar (primary)

- Feature row at bar `t` uses only posts/news with timestamps up to the end of
  bar `t`. Target is `close(t+1) / close(t) - 1`.
- Training rows satisfy `ts <= test_ts - embargo`, embargo = one bar. A training
  row at `test_ts - 1 bar` has a target ending exactly at the test bar's start,
  so its target cannot overlap the test target.
- Posts and news before the first bar or after the last bar end are dropped,
  never clamped.

### Next trading day (secondary)

- For each asset and local trading date `D`, the feature vector is the last bar
  of `D` (all known at that close). The target is
  `close(next trading date) / close(D) - 1`.
- `evaluate_daily` walks calendar dates in order: training rows come only from
  dates strictly before the test date. No same-day row is used for training.
- Daily tests assert the target equals the next session close and that every
  prediction has at least `min_train` earlier labelled daily rows.

### Regression tests

- `test_future_post_does_not_change_past_row` injects a future post and asserts
  the earlier feature vector is identical.
- `test_target_is_next_bar` checks the bar target arithmetic.
- `test_target_is_next_session_close` checks the daily target arithmetic.
- `test_walk_forward_embargo` checks training timestamps end before the test bar.
- `test_walk_forward_has_enough_training_days` checks the daily cutoff.

---

## 5. Error sources and mitigations

| Failure | Why it happens | Mitigation |
|---|---|---|
| Look-ahead | Aligning a post to a bar by day instead of timestamp | UTC timestamps, bucket ends, embargo, no-shuffle splits, injection test |
| Timezone drift | LIHKG HKT, Naver KST, Exa UTC, Yahoo UTC | Everything converted to aware UTC at parse time |
| Alias collision | `700` matching `17000`, `NAVER` matching `naver.com` | Alphanumeric boundaries; numeric-only aliases excluded from keywords |
| Duplicate posts | Same thread returned by several keywords | Dedupe by `(source, post_id, asset)` |
| Stale threads | Search finds old threads with recent replies | Drop items older than the first bar |
| Engagement inflation | Likes/views are snapshots, not final | `log1p` compression; engagement-weighted mean alongside the plain mean |
| Language and sarcasm | Lexicon reads words, not intent | en/zh-HK/ko tables with negation; optional LLM scorer with lexicon fallback |
| Short sample | 10 days, 10 assets | Bootstrap CI, majority/momentum/always-long baselines, explicit caveat |
| Missing news timestamps | Some results have no `publishedDate` | Drop, do not impute |
| API caps | Apify sync 300 s, per-keyword limits | Bounded keywords, per-stock caps, disk cache by day |
| Actor schema drift | Public actors evolve | Contracts documented here; adapter is tolerant; live run reports per-source counts |
| Telegram noise | Keyword search returns unrelated channels | Native-script keywords, two per asset, per-asset alias match after fetch |
| Survivorship | Fixed large-cap list chosen today | Stated as a universe choice, not a breadth study |

---

## 6. Modelling choices

- **Ridge for return.** 20 standardised features, ~500 training rows, closed
  form. The signal-to-noise ratio does not justify anything heavier.
- **Logistic for direction.** Fitted by IRLS/Newton; converges in under ten
  iterations, keeping ~55 walk-forward refits cheap.
- **Per-source features.** `sent_lihkg`, `sent_naver`, `sent_telegram` and their
  log mention counts, so the model can weight sources differently instead of
  consuming one blended score.
- **Baselines are mandatory.** A 62% direction accuracy means nothing if the
  majority class gets 58%. The report prints majority, momentum and always-long
  next to the models. Daily baselines report direction accuracy only; MAE/IC are
  blank because they make no return forecast.
- **Bootstrap CI over out-of-sample hits.** 1,000 resamples, seeded, so the
  interval is reproducible.
- **Feature importance in basis points per standard deviation.** Raw
  coefficients are ~0.005; multiplying by 10,000 makes the table readable.
- **Position band.** Long only if `P(up) >= 0.55` and predicted return
  `> +10 bp`; short only if `P(up) <= 0.45` and `< -10 bp`; otherwise flat.
  This prevents tiny signals from becoming trades.

---

## 7. Feasibility and cost

- Demo: free, deterministic, ~5 seconds on a phone.
- Live: LIHKG 15 keywords × 30 rows ≈ $0.91; Naver 5 × 100 ≈ $1.00;
  Telegram 17 keywords × 8 ≈ $0.34. Total worst case **$2.25**, under the
  default `APIFY_MAX_COST_USD=3.00`. Exa bills per search (10 searches);
  Yahoo is free.
- `assert_within_budget` runs before any paid call and raises if the estimate
  exceeds the cap. `python run.py doctor` prints the same plan without spending.
- No paid dependency is required to prove the pipeline: the synthetic fixture
  plants a weak, known signal so walk-forward logic can be tested end to end.

---

## 8. What this sample cannot prove

Ten days of social chatter on ten large caps is a pipeline demonstration. It
cannot establish a durable edge, and it does not model transaction costs,
slippage, borrow or liquidity. The report says so in plain language. The honest
claim is: the data path works, the alignment is leak-free, and the validation is
chronological. The live result is UNVERIFIED until `python run.py run` is
executed with real tokens.
