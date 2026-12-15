# Submission — CWT HengSeng Sentiment Agent

Author: Samar Rai · samarrai2612@gmail.com · 2026-12-14

## What is verified in this checkout

Executed here, stdlib-only Python, free public endpoints only:

```bash
python run.py doctor          # sources, cost plan ($0.00), readiness — exit 0
python run.py run --days 10   # live pull + full report — exit 0
python run.py demo            # deterministic synthetic run — exit 0
python run.py selftest        # 47 tests — OK
python tools/secret_scan.py   # no secrets — exit 0
python tools/package.py       # release zip, refuses on a secret finding
```

### Live run (LIVE badge, real endpoints, zero cost)

Window 2026-12-02 → 2026-12-15 UTC, 10 assets, 60-minute bars.

| Count | Value |
|---|---|
| Social posts | 459 (Naver 450 · Telegram 9 · LIHKG 0 asset mentions) |
| News items | 145 |
| Price bars | 655 |
| Bar predictions | 600 out-of-sample |
| Next-day predictions | 50 |
| Cost | $0.00 |

Next-bar direction: ridge 49.2% vs 56.3% majority, 95% CI 45.2–53.2%,
Spearman IC +0.039; logistic 52.3%. Next-day direction: ridge 48.0% vs 38.0%
majority (HKEX 52.0%, KRX 44.0%). The models did not beat the majority
baseline on the bar task; the report states it on the page.

**Ablation**, identical splits: price columns only 47.8% (IC −0.014, 4 cols),
sentiment columns only 53.8% (IC −0.031, 15 cols), both 49.2% (IC +0.039,
19 cols). The text layer does the work here and the price columns dilute it in
this window. That is the honest reading of ten days, not a tuned result.

A live sample is committed at `docs/sample_report.html`.

LIHKG is the weak lane and it is visible as such: the site's keyword index
answers with 2017–2018 mega-threads, the category feed is rate-limited from
this host, and the 6 finance threads that survived the gate were about US
names. HKEX asset mentions therefore came from Telegram alone in this window.
The per-source breakdown in `report.html` and `manifest.json` shows the zero.

### Demo run (DEMO badge, synthetic, deterministic)

3,612 posts (LIHKG 1,354 · Naver 1,351 · Telegram 907), 193 news, 600 bars,
55 splits, 550 bar predictions, 50 daily predictions. Logistic direction
accuracy 62.2% vs 50.9% majority; ridge IC +0.401; next-day 48.0% vs 58.0%
majority — below baseline and reported as-is. The fixture plants a weak
sentiment-to-next-bar signal. It proves the pipeline, alignment and
validation, not a market edge.

## What is not verified

- **LIHKG asset mentions in a live window.** The lane runs and returns
  threads; whether those threads mention the five HKEX names is a property of
  the day, not of the code. In the recorded window they did not.
- **Telegram HK coverage.** Channel search returns dated mentions, but only
  for channels that post tickers in English. The recorded window yielded 10.
- **Sustained uptime.** Both remaining social lanes are public endpoints with
  no SLA. They are paced and time-budgeted, and they degrade to zero for a
  source rather than failing the run.
- **Repo hosting.** Public repository: https://github.com/sam5260/cwt-hengseng-sentiment
  (branch `main`, commit `e42f3bf` at first publish).

## Reviewer reproduction

```bash
git clone https://github.com/sam5260/cwt-hengseng-sentiment && cd cwt-hengseng-sentiment
python run.py demo        # no keys, deterministic, writes out/report.html
python run.py selftest    # 47 tests
python run.py run --days 10   # live, still no keys
```

## Endpoints and budget

| Role | Endpoint |
|---|---|
| HKEX social 1 | `https://lihkg.com/api_v2/thread/category` + `/thread/{id}` |
| KRX social 1 | `https://m.stock.naver.com/front-api/discussion/list` |
| HKEX + KRX social 2 | `https://t.me/s/{channel}?q={term}` |
| News | Yahoo Finance RSS, Google News RSS fallback |
| Prices | `https://query2.finance.yahoo.com/v8/finance/chart`, 60m, 10d |

Worst-case estimate at current config: $0.00. `APIFY_MAX_COST_USD` still gates
the run — the guard prices every event first and refuses when the cap cannot
cover the estimate, so a future paid actor cannot slip past it.

## Repo

Published and public: https://github.com/sam5260/cwt-hengseng-sentiment (branch `main`).

`out/`, `out-live/`, `.env*` and `*.zip` were never tracked; the only generated
artifact in history is `docs/sample_report.html`, labelled LIVE in its badge.

Re-check before any future push:

```bash
python tools/secret_scan.py --history   # scans tracked content and history
git status --short                      # no .env, no out/, no *.zip
```

The demo and live outputs are gitignored. To ship a sample, commit exactly one
report as `docs/sample_report.html`, state whether it is LIVE or DEMO in the
README, and note the run date.

## Credential policy

- The pipeline needs no credentials. `.env` stays gitignored anyway so an
  optional OpenAI-compatible scorer can be added without a code change.
- `SUBMISSION_EMAIL.txt` contains no token values.
- If a token ever lands in a file, rotate it before committing.
