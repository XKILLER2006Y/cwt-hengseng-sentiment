# Requirements checklist — CWT HengSeng sentiment brief

Status values: DONE = implemented and executed in this checkout; PARTIAL = built
but a stated piece is unverified; MISSING = not delivered; PENDING = user action.

Last updated: 2026-12-15.

| # | Requirement | Status | Evidence |
|---|---|---|---|
| 1 | Python sentiment pipeline | DONE | `python run.py run` exit 0; live 655 feature rows, 600 out-of-sample bar predictions |
| 2 | Predict asset price at n+1 | DONE | `model.py` next-bar return; `daily.py` next-trading-day close; both in report |
| 3 | At least 2 sentiment sources | DONE | LIHKG, Naver, Telegram, Yahoo/Google news, prices; per-source features `sent_<source>` |
| 4 | Scrape social posts | DONE | `ingest/free.py`: LIHKG `api_v2`, Naver `front-api`, Telegram `t.me/s`. Free public endpoints, no key, no actor |
| 5 | Ingest news | DONE | Yahoo Finance RSS + Google News RSS fallback; 145 live items |
| 6 | 2 different social sources per exchange | DONE (code) / PARTIAL (live) | HKEX LIHKG+Telegram, KRX Naver+Telegram wired and tested; in the live window LIHKG returned 0 asset mentions (forum was on US names), Telegram carried HKEX. Zero shown in `manifest.posts_by_source` |
| 7 | 5 assets per exchange | DONE | `config/assets.json`: 10 assets, 2 exchanges; `doctor` prints 10 across HKEX, KRX |
| 8 | Posts for last 10 days | DONE | Window filter `days=10` applied per source; live window 2026-12-01 → 2026-12-14 |
| 9 | Search by ticker, cashtag, keyword | DONE | `AliasIndex` aliases + cashtags; digit aliases cashtag-only; `telegram_queries`; alias tests |
| 10 | UTC timestamp, text, engagement, follower counts | DONE | `normalize.py` per-source mappings; Naver `views/likes/dislikes`, LIHKG `like_count/dislike_count/reply_count`, Telegram views/forwards |
| 11 | Align posts to price bars | DONE | `features.py` bucket-end alignment; future-post injection test |
| 12 | Per ticker: ticker, name, price, sentiment, direction, position, S/R | DONE | `out/tickers.csv`; report snapshot tables; S/R method column |
| 13 | Visual report sorted by mentions / sentiment, per exchange | DONE | `report.py`: two per-exchange tables; `out/report.html` |
| 14 | Self-contained HTML, inline SVG | DONE | No external assets; price+sentiment, mentions-per-source, predicted-vs-realised |
| 15 | Predict n+1 and check out of sample | DONE | Chronological walk-forward + embargo; live 120 splits, `metrics.json` methods and CIs |
| 16 | Next-trading-day check, per exchange/asset | DONE | `daily.py`; live 50 daily predictions, per-exchange table, per-asset rows |
| 17 | Budget guard / cost cap | DONE | `APIFY_MAX_COST_USD` default 3.00; guard prices each event and refuses over cap; live estimate $0.00; refusal test |
| 18 | LIVE vs DEMO labeling | DONE | Report badge + banner; `manifest.data_label`; badge test both modes |
| 19 | Remove watermark system | DONE | `watermark.py`, checker, verify command, sidecar and guard removed; plain footer + `<meta name="author">` |
| 20 | Keep tests green, add new tests | DONE | 45 tests pass (`python run.py selftest`); free-source, alias, finance-gate, budget, daily, S/R, badge covered |
| 21 | Repo hygiene / secret scan | DONE | `.gitignore` covers `.env*`, `out/`, `out-live/`, `*.zip`; `tools/secret_scan.py` exits 0; package refuses on a finding |
| 22 | Submission docs and email draft | DONE | `docs/SUBMISSION.md`, `SUBMISSION_EMAIL.txt`; no token values |
| 23 | Live scrape + live metrics | DONE | `python run.py run --days 10` exit 0 on 2026-12-15: 459 posts, 145 news, 655 bars, 600 bar predictions, 50 daily, $0.00; ablation price 47.8% / sentiment 53.8% / both 49.2% |
| 24 | Push repo and send link | PENDING | User action; exact commands in `docs/SUBMISSION.md` |
| 25 | Tokens sent separately | N/A | Pipeline needs no credentials; nothing to send |
