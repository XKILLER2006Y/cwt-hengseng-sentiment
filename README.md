# CWT HengSeng Sentiment Agent

Social + news sentiment pipeline for two exchanges, five assets each:

| Exchange | Social sources (2 per exchange) | Assets |
|---|---|---|
| HKEX | LIHKG + Telegram | 0700.HK Tencent · 9988.HK Alibaba · 3690.HK Meituan · 1810.HK Xiaomi · 1299.HK AIA |
| KRX | Naver Finance + Telegram | 005930.KS Samsung Electronics · 000660.KS SK Hynix · 035420.KS NAVER · 035720.KS Kakao · 373220.KS LG Energy Solution |

Every source is a free public endpoint: no Apify token, no Exa key, no account.
News comes from Yahoo Finance RSS with a Google News RSS fallback; prices from
Yahoo chart v8 at 60-minute bars. Every bar gets a feature row from per-source
sentiment, per-source mention counts, news and the price series. A ridge model
predicts the next bar's return and a logistic model its direction, scored
strictly out of sample.

Author: **Samar Rai** · samarrai2612@gmail.com · Python 3.10+, standard library only.
Repository: https://github.com/sam5260/cwt-hengseng-sentiment

---

## What n+1 means

Two readings of the brief are covered and labelled separately:

1. **n+1 bar (primary).** The next 60-minute bar after the current bar:
   `target_ret = close(t+1) / close(t) - 1`. Features at bar `t` use only posts
   and news timestamped up to the end of bar `t`.
2. **n+1 trading day (secondary).** Features from the last bar of each local
   trading date; target is the close-to-close return to the next local trading
   date with bars. Training uses dates strictly before the test date.

Both use chronological walk-forward with an embargo. Nothing is shuffled.

---

## Quick start

```bash
cd cwt-hengseng-sentiment

python run.py doctor      # sources, cost estimate ($0.00), readiness
python run.py run --days 10   # live pull, no keys
python run.py demo        # deterministic synthetic run
python run.py selftest    # unit + integration suite
python tools/secret_scan.py
```

`run` and `demo` both write a self-contained `out/report.html` with inline SVG,
plus the artifacts listed below. A station-style summary is in
[`STARTUP.md`](STARTUP.md).

The report always carries a visible badge: `LIVE` with a live window and real
counts, or `DEMO` with the synthetic banner. The two are never mixed.

---

## Live run

```bash
python run.py doctor          # per-source plan, cost $0.00, keys needed: none
python run.py run --days 10   # ingest, score, walk-forward, report
```

- No environment variables are required. The run is bounded by per-lane
  timeouts and disk-caches each response by day under `out/cache/`, so a rerun
  on the same day makes no network calls.
- A dead or throttled lane logs a warning and contributes zero rows; it does not
  fail the run. The per-source counts in `manifest.json` make that visible.
- If the model does not beat the baselines, the report says so; nothing is
  tuned after seeing the test results.
- **LIVE RUN COMPLETED** in this checkout on 2026-12-14. Numbers below.

### Cost guard

`APIFY_MAX_COST_USD` (default 3.00) still prices every planned event before it
fires and refuses the run when the cap cannot cover the estimate. With public
endpoints the estimate is `$0.00`, so the guard never trips — but a paid actor
cannot be added later without passing through it.

| Source | Items | Endpoint | Estimate |
|---|---|---|---|
| LIHKG | 6 threads | `lihkg.com/api_v2` | $0.00 |
| Naver | 450 posts | `m.stock.naver.com/front-api` | $0.00 |
| Telegram | 32 messages | `t.me/s/<channel>?q=` | $0.00 |
| News | 10 feeds | Yahoo / Google News RSS | $0.00 |
| Prices | 10 symbols | Yahoo chart v8 | $0.00 |
| **Total** | | | **$0.00** |

---

## Pipeline

```
LIHKG api_v2 ───┐
Naver front-api ┼─→ normalise ─→ alias match ─→ dedupe ─→ score ─┐
Telegram t.me/s ┘                                                ├─→ features ─→ walk-forward ─→ report
Yahoo / Google RSS ──────────────────────────────────────────────┤
Yahoo 60m bars ──────────────────────────────────────────────────┘
```

| Stage | Module | Guarantee |
|---|---|---|
| Ingest | `ingest/free.py`, `ingest/prices.py` | public JSON/HTML/RSS endpoints; per-lane cool-down and deadline; disk cache by day; budget guard before any priced call |
| Normalise | `normalize.py` | UTC timestamps, alias/cashtag matching, per-source adapters, dedupe by `(source, post_id, asset)` |
| Score | `sentiment.py` | en / zh-HK / ko finance lexicon with negation; optional OpenAI-compatible scorer with lexicon fallback |
| Features | `features.py` | 19 features per bar; no look-ahead; target = next bar |
| Validate | `validation.py`, `daily.py` | chronological splits, 1-bar embargo, daily walk-forward by calendar date |
| Model | `model.py` | ridge (closed form), logistic (IRLS), majority/momentum/always-long baselines |
| Report | `report.py` | static HTML, LIVE/DEMO badge, per-exchange tables, inline SVG charts, tickers.csv |

### Feature vector (19)

Aggregate: `sent_mean`, `sent_eng`, `sent_disp`, `log_mentions`, `mention_vel`,
`log_reach`, `news_sent`, `divergence`, `ret_1`, `ret_3`, `vol_5`, `volume_z`,
`has_news`.

Per source (`lihkg`, `naver`, `telegram`): `sent_<source>`,
`log_mentions_<source>`.

This is what makes the model consume two social sources per exchange rather
than one blended number.

### Matching rules

- Text aliases match on word boundaries (`tencent`, `騰訊`, `阿里巴巴`).
- Pure-digit aliases (`700`, `3690`) are **cashtags only** (`$700`). Without
  that rule "700 injured" and "3690 people" become Tencent and Meituan.
- LIHKG threads must also pass a finance gate, so a news thread containing
  `赴美團聚` cannot be read as a Meituan mention.

### Validation protocol

- Bars ordered by timestamp; every test timestamp is predicted by a model trained
  only on rows at least one full bar older (embargo = 1 bar, 60 minutes).
- Minimum 40 training rows before the first prediction.
- Metrics: direction accuracy, balanced accuracy, MAE, Spearman IC, 95% seeded
  bootstrap CI over out-of-sample predictions.
- Baselines: majority class, momentum, always long. Daily tables also report
  per-asset and per-exchange results.
- **Ablation.** The same splits are re-run three times: price columns only
  (`ret_1`, `ret_3`, `vol_5`, `volume_z`), text columns only (every `sent_*`,
  `log_mentions*`, `news_sent`, `divergence`, `has_news`), and both. It answers
  the only question the headline metric cannot: whether the social layer earns
  its place next to the price series.

---

## Live results (2026-12-15, free endpoints)

| Metric | Value |
|---|---|
| Window | 2026-12-02 00:00 → 2026-12-15 07:30 UTC |
| Social posts | 459 (naver 450 · telegram 9 · lihkg 0 asset mentions) |
| News / bars / feature rows | 145 / 655 / 655 |
| Walk-forward splits | 120 |
| Out-of-sample bar predictions | 600 |
| Next-day predictions | 50 |
| Ridge direction accuracy (n+1 bar) | 49.2% vs 56.3% majority; 95% CI 45.2–53.2% |
| Logistic direction accuracy | 52.3%; 95% CI 48.5–56.7% |
| Ridge MAE / Spearman IC | 0.00762 / +0.039 |
| Next-day ridge accuracy | 48.0% vs 38.0% majority (HKEX 52.0%, KRX 44.0%, IC −0.158) |
| Cost | $0.00 |

**Ablation, same splits.** Price columns only 47.8% (IC −0.014, 4 cols);
sentiment columns only 53.8% (IC −0.031, 15 cols); both 49.2% (IC +0.039,
19 cols). The text layer carries more directional information than the price
series in this window, and adding price on top of it *lowers* accuracy. That is
the honest reading of a ten-day sample, not a result to tune away.

The best ridge variant still trails the 56.3% majority baseline. Nothing was
re-tuned after seeing these numbers.

**LIHKG is the weak lane.** Its keyword index still answers with 2017–2018
mega-threads; its category feed is live but rate-limits this host after a few
calls. In this window the lane fetched 6 finance threads and all of them were
about US names, so HKEX asset mentions came from Telegram alone. The zero is in
`manifest.json`, in the report's per-source bars, and in this table.

## Demo results (synthetic — not a market claim)

| Metric | Value |
|---|---|
| Posts | 3,612 (lihkg 1,354 · naver 1,351 · telegram 907) |
| News / bars / feature rows | 193 / 600 / 600 |
| Walk-forward splits | 55 |
| Out-of-sample bar predictions | 550 |
| Next-day predictions | 50 |
| Logistic direction accuracy (n+1 bar) | 62.2% vs 50.9% majority; 95% CI 58.2–66.0% |
| Ridge MAE / Spearman IC | 0.00535 / +0.401 |
| Next-day ridge accuracy | 48.0% vs 58.0% majority (below baseline, reported as-is) |

The synthetic generator plants a weak sentiment→next-bar signal so the
walk-forward logic has something honest to find. The next-day result is weak by
construction and is not hidden.

---

## Artifacts (`out/`)

| File | Contents |
|---|---|
| `report.html` | visual report: LIVE/DEMO badge, per-exchange tables sorted by mentions and by sentiment, per-source mention bars, price+sentiment charts, predicted-vs-realised scatter, validation tables |
| `tickers.csv` | one row per asset: ticker, name, price and UTC time, sentiment, direction, position and rule, S/R and method, mentions per source, next-bar and next-day predictions |
| `metrics.json` | bar and daily method scores, CIs, feature importance, split counts |
| `predictions.csv` | every out-of-sample bar prediction with realised outcome |
| `posts.jsonl` / `news.jsonl` / `bars.jsonl` | scored evidence per source |
| `manifest.json` | mode, `data_label`, counts, sources, endpoints, window, seed, validation settings |

`out/`, `out-live/` and `*.zip` are gitignored. Only a labelled sample report
would be committed, after naming its run date.

---

## Tests

```bash
python run.py selftest          # unittest discovery, no network
```

Covers: UTC parsing, alias boundaries and cashtag-only digits, sentiment
polarity and negation, no-lookahead injection, target alignment, walk-forward
embargo, ridge recovery, RSS/Yahoo parsing, Telegram preview parsing, per-source
feature columns, next-day target alignment and walk-forward training cutoff,
support/resistance math, budget guard refusal, plan shape, LIVE vs DEMO badge,
end-to-end demo determinism, CLI smoke.

47 tests at the last run.

---

## Known limits

- Ten days of 60-minute bars is a demonstration window; confidence intervals are
  wide by construction.
- Social sentiment is noisy and non-representative; engagement counts are
  snapshots, not final totals.
- The lexicon handles common finance terms and negation. Sarcasm, slang and
  code-switching are where it fails; the optional LLM scorer exists for that.
- No fees, slippage, borrow or liquidity costs are modelled beyond the 10 bp
  position band. Signals are research output, not investment advice.
- Public endpoints have no SLA. LIHKG throttles aggressively and its search
  index is stale; Telegram previews only expose what a channel posts publicly.
  Both lanes degrade to zero rather than failing the run, and the zero is shown.
- Contractor coverage is a property of the day: on 2026-12-14 HK retail forums
  were discussing US names, so the HKEX social read leaned on Telegram.

---

## Layout

```
config/            assets.json, sources.json (endpoints, budgets, validation)
docs/              research.md, REQUIREMENTS_CHECKLIST.md, SUBMISSION.md,
                   sample_report.html (live sample, committed)
src/hengagent/     pipeline, ingest (free sources), normalize, sentiment,
                   features, daily, validation, model, report, cli
tests/             deterministic unit + integration suite
tools/             package.py, secret_scan.py
run.py             zero-install entrypoint
out/               artifact directory from `run.py demo|run` (gitignored)
out-live/          the recorded live run (gitignored; sample committed in docs/)
```
