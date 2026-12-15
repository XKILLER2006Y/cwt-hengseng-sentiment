# TODO / status — CWT HengSeng Sentiment Agent

Last updated: 2026-12-15. Author: Samar Rai · samarrai2612@gmail.com

Line count: ~4k. Tests: 46, all green. Live run: done, $0.00.

## Done

- [x] Two exchanges, five assets each; alias tables for en / zh-Hant / zh-Hans / ko
- [x] Three free social lanes: LIHKG `api_v2`, Naver `front-api`, Telegram `t.me/s`
      preview search; per-source features
- [x] Free news (Yahoo RSS, Google News fallback) and Yahoo 60-minute bars
- [x] Sentiment: multilingual lexicon with negation; optional OpenAI-compatible scorer
- [x] Features: 19 columns incl. `sent_<source>` and `log_mentions_<source>`
- [x] Walk-forward next-bar validation with 1-bar embargo
- [x] Next-trading-day close prediction, walk-forward by calendar date
- [x] Ridge, logistic, majority/momentum/always-long baselines, seeded bootstrap CI
- [x] Ablation: price-only vs sentiment-only vs both on identical splits, in the
      report and in `metrics.json`
- [x] Budget guard: `APIFY_MAX_COST_USD`, per-event estimate, refuse over cap
- [x] Report: LIVE/DEMO badge, per-exchange mention and sentiment tables, inline
      SVG price+sentiment, mentions per source, predicted-vs-realised scatter
- [x] `tickers.csv` with price+UTC, sentiment, direction, position+rule, S/R+method,
      mentions per source, next-bar and next-day predictions
- [x] Watermark system removed; plain footer and `<meta name="author">` only
- [x] `doctor` with source list, cost plan, readiness; console-encoding hardened
      so a cp1252 terminal cannot kill a successful run
- [x] 46 tests green, including no-lookahead, adapters, budget, daily, S/R, badges,
      and a cp1252 subprocess regression
- [x] Secret scan; `.gitignore` covers `.env*`, `out/`, `out-live/`, `*.zip`
- [x] `docs/REQUIREMENTS_CHECKLIST.md`, `docs/SUBMISSION.md`, `SUBMISSION_EMAIL.txt`
- [x] Deterministic release packaging (`tools/package.py`)
- [x] Live run recorded: 460 posts, 145 news, 655 bars, 600 bar predictions,
      50 daily predictions, cost $0.00
- [x] Live sample report committed as `docs/sample_report.html`
- [x] Git repository initialised, first commit made

## Open

- [ ] Push to a remote and send the link (user action; commands in
      `docs/SUBMISSION.md`)
- [ ] Decide whether the LIHKG lane is worth keeping: it is throttled, its
      keyword index is stale, and it contributed 0 asset mentions in the live
      window. Options: keep as best-effort, swap for a second Telegram/Naver
      lane, or drop it and say HKEX is Telegram-only
- [ ] Tune keyword sets against real hit rates; log assets with too little data
- [ ] Add a per-asset minimum-coverage guard so a thinly covered ticker is
      flagged rather than silently modelled

## Known weaknesses

- Ten days is a demonstration window; the next-day model is below its
  always-long baseline and is reported that way.
- LIHKG contributes no asset mentions in the recorded live window (HK retail
  forums were on US names). HKEX social read is Telegram alone there.
- Public endpoints have no SLA; a lane can return zero on any given day.
- No fees, slippage, borrow or liquidity beyond the 10 bp position band.
- Lexicon misses sarcasm, slang and code-switching; LLM scorer is optional.
