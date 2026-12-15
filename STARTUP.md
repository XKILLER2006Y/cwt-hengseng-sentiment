# CWT HengSeng Sentiment Agent — Startup Guide

**Samar Rai** · samarrai2612@gmail.com · v1.0.0 · Python 3.10+, stdlib only

Two exchanges, five assets each, two social sources per exchange:
HKEX = LIHKG + Telegram, KRX = Naver + Telegram. News via Yahoo Finance RSS
with a Google News RSS fallback; prices via Yahoo 60-minute bars. Every source
is free and public — no token, no account, no spend. The model predicts the next
bar and the next trading day, both checked out of sample.

---

## 1. Run it (no keys, no spend)

```bash
cd cwt-hengseng-sentiment
python run.py doctor          # sources, cost estimate ($0.00), readiness
python run.py demo            # deterministic synthetic run -> out/report.html
python run.py run --days 10   # live pull -> out/report.html
python run.py selftest        # unit + integration suite
python tools/secret_scan.py
```

- Demo is deterministic: same seed → same numbers → same report.
- Demo output is **synthetic** and the report says `DEMO — SYNTHETIC DATA` on a
  visible banner. It proves the pipeline, not a market edge.
- Last verified demo: 3,612 posts (lihkg 1,354 · naver 1,351 · telegram 907),
  193 news, 600 bars, 55 splits, 550 bar predictions, 50 daily predictions.
  Logistic direction accuracy 62.2% vs 50.9% majority; ridge IC +0.401.
  Next-day ridge 48.0% vs 58.0% majority — below baseline, shown as-is.

## 2. Live mode (free, no credentials)

```bash
python run.py doctor          # per-source plan, $0.00 estimate, keys: none
python run.py run --days 10
```

Last verified live run on 2026-12-15:

| Count | Value |
|---|---|
| Social posts | 459 (naver 450 · telegram 9 · lihkg 0 asset mentions) |
| News / bars / feature rows | 145 / 655 / 655 |
| Bar / daily predictions | 600 / 50 |
| Cost | $0.00 |

Ridge next-bar accuracy 49.2% vs 56.3% majority (95% CI 45.2–53.2%, IC +0.039);
logistic 52.3%; next-day ridge 48.0% vs 38.0% majority. Ablation on the same
splits: price only 47.8%, sentiment only 53.8%, both 49.2% — the text layer
carries the signal here and adding price columns lowers accuracy.

`APIFY_MAX_COST_USD` still exists: the guard prices every planned event first and
refuses when the cap cannot cover it. Public endpoints price at $0.00, so it
never trips — but a paid lane could not be added without passing through it.
Responses are cached under `out/cache/` by day, so a rerun spends nothing and
makes no network calls.

The live report carries a `LIVE` badge, run date, window, and per-source counts.
LIHKG is the weak lane: its search index is stale and its category feed
rate-limits this host, so 6 finance threads arrived and none mentioned the five
HKEX names. The zero is in the report and in `manifest.json`.

## 3. Outputs (`out/`)

| File | What it holds |
|---|---|
| `report.html` | deliverable: LIVE/DEMO badge, per-exchange tables, per-source mentions, price+sentiment charts, predicted-vs-realised, validation |
| `tickers.csv` | ticker, name, price+UTC time, sentiment, direction, position+rule, S/R+method, mentions per source, n+1 bar and n+1 day predictions |
| `metrics.json` | bar and daily metrics, CIs, feature importance |
| `predictions.csv` | every out-of-sample bar prediction with realised outcome |
| `posts.jsonl` / `news.jsonl` / `bars.jsonl` | scored evidence |
| `manifest.json` | mode, `data_label`, counts, endpoints, sources, window |

## 4. Where things are

```
run.py                  zero-install entrypoint
src/hengagent/          ingest → normalize → sentiment → features → model → report
src/hengagent/ingest/free.py  LIHKG, Naver, Telegram, RSS, Yahoo chart lanes
src/hengagent/daily.py  next-trading-day close prediction and walk-forward
config/assets.json      10 assets, aliases, CJK and Korean names
config/sources.json     endpoints, lane budgets, validation settings
docs/research.md        source research, leakage controls, cost model
docs/REQUIREMENTS_CHECKLIST.md  brief → status → evidence
docs/SUBMISSION.md      publish and review steps
tools/package.py        deterministic release zip
tools/secret_scan.py    credential scan, fails on a hit
```

## 5. Honest limits

- Ten days × 60-minute bars is a demonstration window; CIs are wide by design.
- Social sentiment is noisy; engagement counts are snapshots.
- No fees, slippage, borrow or liquidity beyond the 10 bp position band.
- Public endpoints have no SLA. LIHKG throttles hard and its keyword index is
  years stale; Telegram previews only expose what a channel posts publicly.
  A dead lane contributes zero and says so instead of failing the run.
- Signals are research output, not investment advice.
