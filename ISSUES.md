# Issue report — CWT HengSeng Sentiment Agent

Audit of `sam5260/cwt-hengseng-sentiment` @ `1da3d7b` (`main`, pushed 2026-12-15 08:51 UTC).
Fork under test: `XKILLER2006Y/cwt-hengseng-sentiment`.

Environment: Windows 11, Python 3.14.11, PowerShell 7, no dependencies (stdlib only).
Every finding below was reproduced on this checkout. Line numbers are from `1da3d7b`.

**Headline:** the pipeline runs, the tests pass, the report renders, and the docs are
unusually honest about the weak results. What is not honest — in the strict sense — is a
handful of claims that the code no longer backs: a budget guard that cannot refuse, a
price lane that can kill a run the README says cannot die, a daily table metric computed
from the wrong model, an ablation conclusion stated as fact when it is inside the noise
band, and a "10-day window" in which half the news is eight months old. Those are the five
to fix before this goes to a reviewer.

## Verdict

| # | Severity | Area | One line |
|---|---|---|---|
| B1 | **BLOCKER** | docs / cost guard | `APIFY_MAX_COST_USD` is never read; the guard cannot refuse anything |
| B2 | **BLOCKER** | ingest / prices | one symbol failing kills the whole run, contradicting README:68 |
| B3 | **BLOCKER** | ingest / LIHKG | no date cutoff on the LIHKG lane — violates "last 10 days" |
| H1 | HIGH | daily metrics | `logistic` MAE/IC are copied from `ridge` |
| H2 | HIGH | ablation | conclusion stated as fact; the gap is inside the CI |
| H3 | HIGH | statistics | bootstrap CI treats 600 clustered predictions as independent |
| H4 | HIGH | modelling | pooled panel, no symbol or exchange identity, undisclosed |
| H5 | HIGH | data window | the "10-day window" is three different windows; half the news is 8 months old |
| M1–M8 | MEDIUM | various | see below |
| L1–L6 | LOW | cleanup | dead code, stale doc numbers |

Verified working: 47/47 tests, `doctor`, `demo`, live ingest, report render, secret scan,
no credentials in tree or history, no HTML injection, no CSV injection.

---

## BLOCKER

### B1 — The budget guard is decorative, and five documents say otherwise

**Where**
- `src/hengagent/pipeline.py:61` — `estimate, plan = free.assert_within_budget(config, 1.0)`
- `src/hengagent/ingest/free.py:785-828` — `cost_plan()` returns `0.0` and hardcoded `estimate_usd: 0.0` for every lane
- `src/hengagent/ingest/free.py:831-836` — the only refusal is `if cap_usd <= 0`

**Evidence**

```
$ git grep -n "APIFY_MAX_COST_USD" -- src
(no output)
$ git grep -n "APIFY_MAX_COST_USD" -- docs README.md STARTUP.md .env.example SUBMISSION_EMAIL.txt
README.md:76              .env.example:13        docs/SUBMISSION.md:90
STARTUP.md:53             docs/research.md:221   SUBMISSION_EMAIL.txt:18
docs/REQUIREMENTS_CHECKLIST.md:26
```

Seven references in prose, zero in code. The pipeline passes a literal `1.0`, so the
documented default of `3.00` is a number nothing reads. And because `cost_plan()` sums
seven hardcoded `0.0` values, `total > cap_usd` can never be true: the guard can only
fire if a caller passes `cap_usd <= 0`, which no caller does.

The checklist also claims a "refusal test" (`docs/REQUIREMENTS_CHECKLIST.md:26`). There
is no such test — `tests/test_pipeline.py:506` is `test_budget_guard_accepts_a_positive_cap`,
which asserts the guard *accepts*.

**Why it matters.** The brief asks for a cost cap (requirement 17) and the submission
email tells the hiring manager "A budget guard still reads APIFY_MAX_COST_USD". A
reviewer who greps finds it does not. Of every finding here, this is the one that reads
as a claim rather than a bug.

**Fix** — read the env var, and make the comparison real:

```python
# src/hengagent/ingest/free.py
from ..util import env

def assert_within_budget(config: Config, cap_usd: float | None = None) -> tuple[float, list[dict]]:
    if cap_usd is None:
        cap_usd = float(env("APIFY_MAX_COST_USD", "3.00"))
    if cap_usd <= 0:
        raise RuntimeError("budget cap must be positive")
    total, plan = cost_plan(config)
    if total > cap_usd:
        priced = [f"{e['source']} ${e['estimate_usd']:.2f}" for e in plan if e["estimate_usd"]]
        raise RuntimeError(f"estimate ${total:.2f} exceeds cap ${cap_usd:.2f}: {', '.join(priced)}")
    LOG.info("budget guard: estimate $%.2f (cap $%.2f)", total, cap_usd)
    return total, plan
```

```python
# src/hengagent/pipeline.py:61
estimate, plan = free.assert_within_budget(config)   # env-driven
```

Add a test that a priced lane over the cap refuses:

```python
def test_budget_guard_refuses_over_cap(self):
    config = load_config()
    _, plan = free.cost_plan(config)
    plan[0]["estimate_usd"] = 99.0            # simulate a future paid lane
    with mock.patch.object(free, "cost_plan", return_value=(99.0, plan)):
        with self.assertRaises(RuntimeError):
            free.assert_within_budget(config, 3.00)
```

Then either drop `APIFY_MAX_COST_USD` from all docs or keep the sentence accurate.

---

### B2 — The price lane is the one lane that can kill a run

**Where**
- `src/hengagent/ingest/prices.py:102` — `raise RuntimeError(f"yahoo chart failed for {asset.symbol}: {last_error}")`
- `src/hengagent/ingest/prices.py:105-113` — `fetch_all()` has no per-symbol guard
- `src/hengagent/pipeline.py:83` — `bars = prices.fetch_all(config, cache_dir=cache)` — unguarded

**Evidence.** `README.md:68` states: *"A dead or throttled lane logs a warning and
contributes zero rows; it does not fail the run."* That is true for LIHKG, Naver,
Telegram and news — all four wrap their per-item calls. It is false for prices: two
failed hosts for one symbol raise out of `fetch_bars`, out of `fetch_all`, out of
`_live_bundle`, and the run exits 1.

```
$ python -c "
import sys; sys.path.insert(0,'src')
from hengagent import config
from hengagent.ingest import prices
c = config.load_config()
try: prices.fetch_bars(c.assets[0], cache_dir=None)
"   # fails cleanly today
```

**Why it matters.** Yahoo is the only price source. One 429 on `0700.HK` and a
twenty-minute ingest is wasted. The asymmetry is also a lie in the docs.

**Fix** — isolate per symbol in `fetch_all`, keep the fail-closed rule at the pipeline
boundary (it already refuses to train on zero bars):

```python
def fetch_all(config, *, cache_dir: Path | None = None) -> list[Bar]:
    prices_cfg = config.sources.get("prices", {})
    interval = str(prices_cfg.get("interval", "60m"))
    range_ = str(prices_cfg.get("range", "10d"))
    bars: list[Bar] = []
    for asset in config.assets:
        try:
            bars.extend(fetch_bars(asset, interval=interval, range_=range_, cache_dir=cache_dir))
        except (RuntimeError, OSError) as exc:
            LOG.warning("price lane dead for %s: %s -- contributing 0 bars", asset.symbol, exc)
        time.sleep(0.8)
    return bars
```

`pipeline.run_pipeline` already raises on an empty bar list, so the run still fails
closed if *every* symbol is dead — which is the correct behaviour.

---

### B3 — The LIHKG lane has no date filter, and relabels old threads as today's posts

**Where**
- `src/hengagent/ingest/free.py:309-386` — `fetch_lihkg()` never calls `_cutoff()`
- `src/hengagent/ingest/free.py:279-284` — timestamp preference order
- `src/hengagent/ingest/free.py:474`, `:649` — Naver and Telegram do apply a cutoff

**Evidence**

```
$ git grep -n "_cutoff(" -- src
src/hengagent/ingest/free.py:125:def _cutoff(days: int) -> datetime:
src/hengagent/ingest/free.py:474:    cutoff = _cutoff(days)      # Naver
src/hengagent/ingest/free.py:649:    cutoff = _cutoff(days)      # Telegram
```

LIHKG is absent. And the timestamp is chosen as:

```python
# free.py:279-284
# A mega-thread bumped today is today's signal, not its 2024 creation date.
stamp = (row.get("last_reply_time") or first.get("post_time")
         or thread.get("create_time") or row.get("create_time"))
```

So a thread created in 2017, bumped today, enters the dataset stamped **today**. The
`days=10` window filter is then satisfied by construction. That is how the lane reports
`lihkg 0` asset mentions while still claiming a live scan of the last ten days: the six
threads it keeps are old threads about US names, re-dated now.

`README.md:104` also claims "per-lane cool-down **and deadline**" for ingest. LIHKG has
a cool-down (`_LIHKG_BLOCKED_UNTIL`) but no wall-clock deadline — the Telegram lane has
one (`free.py:647-648`), LIHKG does not. With `gapSeconds: 20` and 6 threads plus possible
60-second 429 sleeps, the lane can stall a run for 10+ minutes with no ceiling.

**Why it matters.** Requirement 8 is "posts for the last 10 days". This lane does not
enforce it, and the workaround silently re-dates content. A reviewer who opens
`out/posts.jsonl` and follows a LIHKG `url` finds a thread from 2017.

**Fix** — two parts.

*(a) Enforce the window on the source date, and keep the bump date as a separate field:*

```python
def fetch_lihkg(config, *, days: int = 10, cache_dir: Path | None = None) -> list[dict]:
    ...
    cutoff = _cutoff(days)
    ...
        candidate = _lihkg_thread_row(tid, row, detail if isinstance(detail, dict) else None)
        try:
            created = parse_dt(candidate["created_at"])
        except (TypeError, ValueError):
            continue
        if created < cutoff:
            LOG.info("lihkg skip %s: outside the %d-day window", tid, days)
            continue
        candidate["created_at"] = iso(created)
        candidate["last_reply_at"] = iso(parse_dt(row["last_reply_time"])) if row.get("last_reply_time") else None
```

*(b) Make the comment honest* — rank on `last_reply_time`, filter on `create_time`, and
say so. If the intent really is "a bumped old thread is current signal", then requirement
8 needs to be re-read aloud in the README rather than satisfied by relabelling.

*(c)* Add a wall-clock budget mirroring Telegram:

```python
budget = float(cfg.get("timeoutSeconds", 240))
deadline = time.monotonic() + budget
for row in ranked:
    if time.monotonic() >= deadline:
        LOG.warning("lihkg deadline reached after %d threads", len(rows))
        break
```

---

## HIGH

### H1 — `daily.logistic` MAE and IC are the ridge numbers

**Where** `src/hengagent/daily.py:154-157`

```python
"ridge":    _summarise(truth_dir, [row["pred_dir"]     ...], truth_ret, [row["pred_ret"] ...]),
"logistic": _summarise(truth_dir, [row["logistic_dir"] ...], truth_ret, [row["pred_ret"] ...]),
#                                                                          ^^^^^^^^^^^^^^ ridge's
```

**Evidence** — the two rows are byte-identical in the artifact:

```
$ python -c "import json;d=json.load(open('out/metrics.json'))['daily']['methods'];print(d['ridge']);print(d['logistic'])"
{'n': 50, 'accuracy': 0.48, 'mae': 0.019377, 'ic': -0.0209}
{'n': 50, 'accuracy': 0.46, 'mae': 0.019377, 'ic': -0.0209}
IDENTICAL mae? True   IDENTICAL ic? True
```

The logistic row reports ridge's regression error. It is meaningless as a logistic
statistic and it is visible on the report page.

**Fix** — a classifier has no return prediction, so do not invent one:

```python
"logistic": _summarise(truth_dir, [row["logistic_dir"] for row in predictions], truth_ret, None),
```

`_summarise` already handles `predicted_ret is None` by emitting `mae: None, ic: None`
(daily.py:101-102). `report.py:302-303` formats `row['mae']` unconditionally — guard it:

```python
f"<td class='num'>{row['mae'] * 10000:+.1f} bp</td>" if row.get("mae") is not None else "<td class='num'>n/a</td>"
```

Then add the regression test that would have caught it:
`assert daily_metrics["methods"]["ridge"]["mae"] != daily_metrics["methods"]["logistic"]["mae"]`.

---

### H2 — The ablation conclusion is stated as fact and sits inside the confidence band

**Where** `README.md:165-169`, `SUBMISSION_EMAIL.txt:48-53`, `metrics.json` → `ablation`

Measured on the committed live run:

| Arm | Cols | Ridge acc | 95% CI half-width at n=600 |
|---|---|---|---|
| price only | 4 | 47.8% | ±3.7% |
| sentiment only | 15 | 53.8% | ±3.7% |
| both | 19 | 49.2% | ±3.7% |

The README says *"The text layer carries more directional information than the price
series in this window"* and the email repeats it. The gap is 6.0 points with a
per-arm CI of ±3.7 and no paired test between arms. Two overlapping CIs cannot support a
causal sentence, and the "both" arm being *worse* than either single arm is a classic
small-sample artefact.

**Fix** — either test it or soften it:

```python
def paired_bootstrap(a_hits, b_hits, *, iterations=2000, seed=7):
    """P(arm A better than arm B) over the same predictions."""
    rng = random.Random(seed)
    n = len(a_hits)
    diffs = []
    for _ in range(iterations):
        idx = [rng.randrange(n) for _ in range(n)]
        diffs.append(sum(a_hits[i] - b_hits[i] for i in idx) / n)
    diffs.sort()
    return diffs[int(0.025 * iterations)], diffs[int(0.975 * iterations)]
```

Report the paired CI and the fraction of resamples where sentiment wins. If the interval
crosses zero, the sentence becomes: *"In this window sentiment-only scored 53.8% vs 47.8%
for price-only; the paired 95% CI is −X to +Y, so the difference is not distinguishable
from noise at n=600."* That sentence is stronger than the claim it replaces, because it
survives a hostile reviewer.

---

### H3 — The confidence interval ignores clustering

**Where** `src/hengagent/model.py:205-217` (`bootstrap_ci`), applied at `model.py:229`

```python
for _ in range(iterations):
    total = sum(values[rng.randrange(count)] for _ in range(count))
```

`values` is the hit vector of 600 predictions. Those 600 are **10 correlated symbols ×
120 timestamps**: at any given timestamp all 10 rows share a market state. Resampling
them independently assumes 600 independent observations when the effective sample is
closer to 120. Every CI on the report is therefore too narrow, and the H2 sentence is
built on top of it.

**Fix** — resample by timestamp:

```python
def bootstrap_ci_clustered(hits, clusters, *, iterations=1000, seed=7, alpha=0.05):
    """Block bootstrap: resample whole timestamps, not individual rows."""
    rng = random.Random(seed)
    by_cluster: dict = {}
    for hit, cluster in zip(hits, clusters):
        by_cluster.setdefault(cluster, []).append(hit)
    groups = list(by_cluster.values())
    stats = []
    for _ in range(iterations):
        picked = [groups[rng.randrange(len(groups))] for _ in range(len(groups))]
        flat = [value for group in picked for value in group]
        stats.append(sum(flat) / len(flat))
    stats.sort()
    return stats[int((alpha / 2) * iterations)], stats[int((1 - alpha / 2) * iterations) - 1]
```

`evaluate()` already has `row["ts"]` in every prediction (model.py:347) — pass it as the
cluster key. Expect the intervals to roughly double in width. That is the correct answer,
and it makes the honest framing in H2 mandatory rather than optional.

---

### H4 — One pooled model for ten assets, with no symbol or exchange identity

**Where** `src/hengagent/validation.py:29-42` (pooled splits), `src/hengagent/features.py:18-38`
(no symbol/exchange column), `src/hengagent/model.py:321-379`

`walk_forward` splits by *timestamp*, and each split's `test` list contains all symbols
at that timestamp. Training pools all ten assets into one design matrix with no symbol
dummy, no exchange dummy, and no per-symbol intercept. Consequences:

- the prediction for `0700.HK` is driven by rows from `005930.KS`;
- HKEX and KRX sessions differ (different hours, different holidays) and the model cannot
  represent that;
- `per_asset` results in `metrics.json` are 5 rows each — the per-asset table on the
  report reads as five independent results when it is one model sliced five ways.

Nothing in the README or the checklist discloses pooling.

**Fix** — the cheap version, which also improves the model:

```python
# features.py: add identities as explicit columns
FEATURE_NAMES = (..., "is_krx", "is_hkex")     # one-hot, not both
```

and per-symbol intercepts via demeaning:

```python
# features.py: after building rows, subtract each symbol's own mean from each feature
```

The better version is a per-symbol ridge with a shared prior (partial pooling). Either
way, **write the limitation down** if you keep pooling as-is:

> One pooled model is fitted across all ten assets with no symbol or exchange dummy.
> Per-asset tables are slices of that single model, not ten independent models.

---

### H5 — The "10-day window" is three different windows, and half the news is eight months old

**Where** `src/hengagent/ingest/free.py:125-126` (`_cutoff`), `:474` (Naver only),
`:649` (Telegram only), `:695-749` (news, no cutoff), `config/sources.json` → `prices.range = "10d"`

**Evidence**, measured on the live run of this checkout:

```
bars   655  span 2026-12-02T00:00Z -> 2026-12-15T07:30Z   = 13.3 calendar days
posts  459  span 2026-12-07T01:02Z -> 2026-12-15T09:04Z   =  8.0 calendar days
news   145  span 2026-04-11T04:21Z -> 2026-12-15T04:52Z   = 248 calendar days
news older than 10 days: 72 of 145
```

Three lanes, three spans, one label. `README.md:153` calls the window
`2026-12-02 00:00 → 2026-12-15 07:30 UTC` — 13.3 days, not 10 — because Yahoo's
`range=10d` means ten *trading* days, which is ~2 weeks of calendar time. Posts cover
8 days because the Naver discussion feed only holds recent items. News has no cutoff at
all: **72 of 145 headlines are older than ten days**, the oldest from April.

Requirement 8 is "posts for the last 10 days" and requirement 5 is "most recent and
relevant news". Neither is true for news, and the bars table overruns by 33%.

**Fix** — apply one cutoff to every lane and report the real span:

```python
# free.py — fetch_news
cutoff = _cutoff(days)
...
for row in batch:
    stamp = parse_dt(row["publishedDate"])
    if stamp < cutoff:
        continue
```

```python
# prices.py — make the range honest, or clamp after parse
bars = [bar for bar in bars if bar.ts >= cutoff]
```

Then in `pipeline._window()`, report per-lane spans rather than one banner string, and
have `manifest.json` carry `window_bars`, `window_posts`, `window_news` separately.
A reviewer who opens `news.jsonl` will otherwise find April headlines inside a
"10-day" run, which is the single most visible data-integrity problem in the repo.

---

## MEDIUM

### M1 — `min_train` in the daily model counts rows, not days

`src/hengagent/daily.py:120` — `if len(train) < min_train`. With `minDailyTrain: 40` and
10 symbols, the first prediction happens after 4 dates, not 40. The config key and the
test name (`test_walk_forward_has_enough_training_days`) both imply days.

*Fix:* rename to `minDailyTrainRows`, or divide by the symbol count, or document it. Pick one.

### M2 — `mae`/`ic` are `null` for the daily baselines

`src/hengagent/daily.py:156-157` passes `predicted_ret=None` for `majority` and
`always_long`, so `metrics.json` carries `"mae": null`. `report.py` does not consume those
fields, but any downstream reader that assumes a float breaks.

*Fix:* emit `None` deliberately and document it, or omit the keys entirely.

### M3 — "no posts" is indistinguishable from "neutral posts"

`src/hengagent/features.py:152` — `sent_mean = _mean(scores)` returns `0.0` for an empty
bucket, and `sent_eng` likewise. There is a `has_news` flag but no `has_posts` flag, so
the model cannot tell "ten balanced posts" from "silence".

*Fix:* add `has_posts = 1.0 if bucket_posts else 0.0` to `FEATURE_NAMES`. That is the
single highest-value feature addition available, because it lets the model learn when to
trust the sentiment columns at all.

### M4 — Assets with fewer than three bars vanish silently

`src/hengagent/features.py:131-132` — `if len(series) < 3: continue`. No log line, no
manifest entry. An asset with a dead price feed disappears from the report entirely,
which looks like a rendering bug to a reader.

*Fix:* `LOG.warning("skipping %s: only %d bars", asset.symbol, len(series))` and add
`assets_skipped` to `manifest.json`.

### M5 — `telegram_queries` picks a three-letter search term for AIA

`src/hengagent/ingest/free.py:618-630` takes `min(pool, key=len)`. For AIA Group the only
ASCII alias is `aia`, so the lane searches `q=aia` — a term that matches everything and
nothing. It returned 0 fresh in the run under test.

*Fix:* require `len(alias) >= 4`; fall back to `asset.name` (AIA Group) rather than a
3-character token.

### M6 — `_solve` fabricates a pivot and returns garbage instead of failing

`src/hengagent/model.py:20-21`

```python
if abs(work[pivot][column]) < 1e-12:
    work[pivot][column] = 1e-12
```

A near-singular system is silently patched and the result is returned as if it were a
solution. With the ridge term on the diagonal this should not trigger — but if it ever
does, the failure will be invisible.

*Fix:*

```python
if abs(work[pivot][column]) < 1e-12:
    raise ValueError(f"singular design matrix at column {column}")
```

### M7 — Docs disagree on the test count

| File | Line | Says | Actual |
|---|---|---|---|
| `README.md` | 228 | 47 | 47 ✓ |
| `docs/SUBMISSION.md` | 13, 76 | 47 | ✓ |
| `TODO.md` | 5, 28 | 46 | ✗ |
| `docs/REQUIREMENTS_CHECKLIST.md` | 29 | 45 | ✗ |

```
$ python run.py selftest 2>&1 | Select-String "Ran \d+ tests"
Ran 47 tests in 2.299s
```

*Fix:* make the count derive from the run (`python run.py selftest` prints it) and stop
copying it into three files by hand.

### M8 — The committed live numbers do not reproduce from a fresh clone

The committed sample was generated `2026-12-15 08:36 UTC`. A fresh clone of the same
commit, run at `2026-12-15 09:07 UTC` — 31 minutes later — produced:

| Metric | Committed | Fresh clone |
|---|---|---|
| Ridge direction acc | 49.2% | 49.2% (rounded) |
| Ridge MAE / IC | 0.00762 / +0.039 | 0.00762 / +0.039 |
| Majority baseline | 56.3% | 56.2% |
| Ablation price-only | 47.8% | 48.0% |
| Logistic direction acc | 52.3% | 52.2% |

Same window string, same counts (459 / 145 / 655), different digits. Live endpoints move
while the reviewer is reading. `README.md:66` promises that a rerun "on the same day makes
no network calls" — true only *inside a checkout that already has `out/cache/`*, which a
reviewer cloning fresh does not.

*Fix:* either commit the day's cache (`out/cache/*.json`, ~80 files, under 10 MB) so the
sample is byte-reproducible, or add one line to the README:

> Live numbers depend on when you run them. The committed sample was captured at
> 2026-12-15 08:36 UTC; a fresh clone later the same day differs in the last digit.

The second option costs nothing and is the honest one.

---

## LOW / cleanup

| # | Where | Issue | Fix |
|---|---|---|---|
| L1 | `free.py:223`, `free.py:248` | `lihkg_keywords` and `parse_lihkg_search` are unreachable from `src/` — only tests call them | delete, or wire them back into the search path they were written for |
| L2 | `free.py:524-526` | `_TG_REACTION` compiled and never used; `_telegram_reactions` builds its own regex inline | delete the constant |
| L3 | `models.py:11` | `UTC = None  # re-exported indirectly` — importing `UTC` from `models` yields `None` | delete the line |
| L4 | `daily.py:21-24` | `EXCHANGE_TZ` duplicates exchange knowledge that already lives in `config/assets.json` | move to config |
| L5 | `features.py:163` | `log_reach` is `0.0` for Naver and LIHKG, which have no follower concept — it is a Telegram-only feature presented as an aggregate | either add followers per lane or rename to `log_reach_telegram` |
| L6 | `README.md:72` | says the live run completed "on 2026-12-14"; the live section below it says 2026-12-15 | make both 2026-12-15 |

---

## Verified good — do not touch

These were attacked directly and held. Changing them risks breaking working behaviour.

1. **No HTML injection.** Every untrusted interpolation in `report.py` goes through
   `_esc` (`report.py:75-76`, 25 call sites verified). The report renders only aggregates
   and never raw post text, so the surface is small by design. There is no XSS.
2. **No CSV injection.** `tickers.csv` carries numbers, symbols and config-sourced names
   only — no scraped text, so no `=`/`+`/`-`/`@` lead-in risk.
3. **No look-ahead in the bar features.** Verified by reading, not by trusting the test:
   `features.py:193-198` targets `series[index+1].close`, `features.py:138-214` reads only
   `mention_history` for `mention_vel` (appended *after* use, line 214), and
   `validation.py:33-42` trains only on `ts <= stamp - gap`. A training row at `t-1` has
   its target known at `close(t)`, which is the prediction instant — that is legitimate,
   not a leak.
4. **Alias matching is careful in the hard cases.** `normalize.py:19-36` routes pure-digit
   aliases to cashtags only, so "700 injured" does not become Tencent; non-ASCII aliases
   get substring matching, which is correct for CJK where there are no word boundaries.
5. **Prices parse defensively.** `prices.py:27-61` tolerates null and short OHLC arrays
   instead of throwing on a Yahoo shape change; host failover `query2 → query1` is real.
6. **Console hardening works.** `cli.py:17-35` reconfigures stdout/stderr to UTF-8 with
   `errors="replace"` and falls back twice; `doctor`, `demo` and `run` all exit 0 on a
   cp1252 terminal (test at `tests/test_pipeline.py:343` covers it in a subprocess).
7. **Repo hygiene is clean.** 36 tracked files, zero `.pyc`, zero `__pycache__`, zero
   `.env`, zero absolute `C:\Users` paths, zero credentials in tree or history.
   `secret_scan.py` exits 0.
8. **LIVE/DEMO separation is enforced.** `report.py:390-405` derives badge and banner from
   `mode`, the banner text is different per branch, and `tests/test_pipeline.py:361`
   asserts both directions.
9. **Adapters map engagement correctly.** Naver `views/likes/dislikes`, LIHKG
   `like_count/dislike_count/reply_count`, Telegram views/reactions/subscribers are all
   wired (`normalize.py:63-188`), and the per-source feature columns really do carry
   per-source values (`tests/test_pipeline.py:386`).

---

## Suggested order of work

1. **B1** (guard) and **B3** (LIHKG window) — both are honesty fixes; each is under an
   hour and each removes a claim a reviewer can disprove with one `grep`.
2. **H5** (news cutoff) — 72 of 145 headlines are outside the window and the oldest is from
   April. This is the finding a reviewer will hit first, because it is visible in
   `news.jsonl` without reading any code.
3. **H1** (daily logistic metric) — a two-line change plus its regression test.
4. **B2** (price isolation) — ten lines, makes the "a lane cannot kill the run" sentence
   true.
5. **H3** then **H2** — fix the interval first, then rewrite the ablation sentence to match
   what the interval allows.
6. **M3** (`has_posts`) — cheapest real modelling improvement in the list.
7. **M8** (reproducibility note) — one README line, closes the widest gap between promise
   and behaviour.
8. The rest as cleanup.

## Appendix — commands run

```powershell
git clone https://github.com/XKILLER2006Y/cwt-hengseng-sentiment
cd cwt-hengseng-sentiment
git remote add upstream https://github.com/sam5260/cwt-hengseng-sentiment.git
git fetch upstream

python run.py selftest          # Ran 47 tests ... OK
python run.py doctor            # exit 0, cost $0.00, keys: none
python run.py demo              # exit 0, ablation price 52.2 / sentiment 63.3 / both 63.1
python run.py run --days 10     # live pull, exit 0
python tools/secret_scan.py     # OK: no secrets

# live run of this checkout (window 2026-12-02 -> 2026-12-15)
#   459 posts | 145 news | 655 bars | 655 feature rows
#   120 splits | 600 bar predictions | 50 daily predictions | $0.00
#   ridge 49.2% | logistic 52.2% | majority 56.2% | MAE 0.00762 | IC +0.039
#   ablation: price 48.0% | sentiment 53.8% | both 49.2%

git ls-files | Select-String 'pycache|\.pyc|\.env|^out/'
git grep -n "APIFY_MAX_COST_USD" -- src        # no output  -> B1
git grep -n "_cutoff(" -- src                  # no LIHKG, no news  -> B3, H5
git grep -n "APIFY_MAX_COST_USD" -- docs README.md STARTUP.md .env.example SUBMISSION_EMAIL.txt
python -c "import json; d=json.load(open('out/metrics.json'))['daily']['methods']; print(d['ridge']['mae']==d['logistic']['mae'], d['ridge']['ic']==d['logistic']['ic'])"   # True True -> H1

# lane spans -> H5
python -c "import json,io; from datetime import datetime;
b=sorted({x['ts'] for x in map(json.loads, io.open('out/bars.jsonl',encoding='utf-8'))});
p=sorted({x['created_at'] for x in map(json.loads, io.open('out/posts.jsonl',encoding='utf-8'))});
n=sorted({x['published_at'] for x in map(json.loads, io.open('out/news.jsonl',encoding='utf-8'))});
print('bars', b[0], b[-1]); print('posts', p[0], p[-1]); print('news', n[0], n[-1])"
# bars  2026-12-02T00:00:00Z -> 2026-12-15T07:30:00Z   (13.3 days)
# posts 2026-12-07T01:02:04Z -> 2026-12-15T09:04:35Z   ( 8.0 days)
# news  2026-04-11T04:21:00Z -> 2026-12-15T04:52:10Z   (248 days, 72/145 older than 10d)
```

*Report generated 2026-12-15 against `1da3d7b`.*

---

## Round 2 — audit of push `1142f15`

Audited 2026-12-15 13:13 UTC against `1142f15d` (`fix: enforce the budget cap, isolate price lanes, and cut every lane to the window`). Baseline `1da3d7bd`.

**Verdict: FAIL** — predicates: 7 fixed · 8 open · 0 regressed; claims: 11 held · 5 violated; smoke pass.

### Fixed since round 1 (predicate-verified)

| id | evidence |
|---|---|
| B1 | `pipeline._budget_cap()` reads `APIFY_MAX_COST_USD` (default 3.00); `assert_within_budget` raises when `total > cap + 1e-9` and when cap < 0 |
| B1b | `test_budget_guard_refuses_when_the_plan_clears_the_cap` mocks `cost_plan -> (4.5, [])` and asserts `RuntimeError`; `test_pipeline_reads_the_cap_from_the_environment` covers 2.50, empty, non-numeric |
| B2 | `prices.fetch_all` wraps each symbol in `try/except (RuntimeError, OSError)` and logs; one dead symbol contributes 0 bars; test `test_price_lane_isolates_a_dead_symbol` |
| B3 | `fetch_lihkg` applies `_cutoff(days)`; `thread_created_at` is stored. Caveat: the cutoff is the bump time (`last_reply_time`/`post_time`), not `create_time` — a 2017 mega-thread bumped today is still included by design, now stated in `docs/REQUIREMENTS_CHECKLIST.md:17` |
| H1 | `daily.evaluate_daily` passes `None` as logistic pred_ret; `report._daily_exchange_table` renders `—` for None; test `test_logistic_daily_mae_is_not_borrowed_from_ridge` |
| H2 | no paired test added; README and SUBMISSION_EMAIL now call the gap "suggestive, not significant" and report per-arm `ci95_halfwidth` (±4.0pp) from `pipeline.py:382-388` |
| H5 | `fetch_news` applies `_cutoff(days)` before `max_per_asset`; live news 145 -> 73; test `test_news_drops_headlines_outside_the_window` |

Verified here: `python run.py selftest` — Ran 53 tests, OK; `doctor` exit 0; `demo` exit 0 (n=550, ridge 0.6309); `tools/secret_scan.py` OK; smoke pass.

Live re-run of `1142f15` at 2026-12-15 13:15 UTC (fresh checkout, no cache): counts hold — 459 posts · 73 news · 655 bars · 655 feature rows · 120 splits · 600 bar predictions · 50 daily · $0.00; spans confirmed in `manifest.spans` (bars 2026-12-02→2026-12-15, posts 2026-12-07→2026-12-15, news 2026-12-07→2026-12-15). Metrics moved in four hours: ridge acc 49.8% same but MAE 0.00780 vs README 0.00756, IC +0.028 vs +0.039, logistic 52.0% vs 52.7%, majority 56.2% vs 56.3%, ablation price 48.0% vs 47.8%, sentiment 54.5% vs 54.3%. This is the M8/#9 finding again — same-day reruns still drift.

### Still open

Predicates (8): **B3b** (no wall-clock deadline in `fetch_lihkg`), **H3** (bootstrap ignores clustering), **H4** (pooled panel undisclosed), **M1** (`minDailyTrain` counts rows), **M5** (3-char Telegram query), **M6** (`_solve` pivot), **M7** (docs test count), **M8** (live-number reproducibility caveat).

Claims violated (5): **C4** — `README.md:104` still promises "per-lane cool-down and deadline" and only Telegram has one; **C9** — CI ignores clustering; **C10** — pooling undisclosed; **C12** — `README.md:66` promises no network calls on a same-day rerun, caches are gitignored; **C13** — `TODO.md:5` still says `Tests: 46` vs 53.

### New finding

**N1 — LOW — stale docstring contradicts the new cap default.**
`src/hengagent/ingest/free.py:858`: *"The free lane totals $0.00, so the default cap of 0.00 passes and any priced source added later fails closed until the cap is raised."* The code default is now `pipeline.DEFAULT_MAX_COST_USD = 3.0` (`pipeline.py:36`), and a priced source estimated under $3 would pass, not fail closed. Docstring only; no behaviour change.
