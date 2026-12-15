"""Command line entrypoint: demo, run, doctor, selftest."""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

from . import AUTHOR_EMAIL, PROJECT_NAME, VERSION
from .config import load_config, project_root
from .ingest import free
from .pipeline import DEMO_DAYS, run_pipeline
from .util import LOG, setup_logging


def harden_console() -> None:
    """Make stdout/stderr survive a non-UTF-8 console.

    Windows consoles default to cp1252; a single `->`-style glyph or a CJK
    asset name then raises UnicodeEncodeError and kills an otherwise successful
    run. Reconfigure to UTF-8 where possible, then degrade to replacement
    characters instead of raising.
    """
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            try:
                stream.reconfigure(errors="replace")
            except (AttributeError, OSError, ValueError):
                pass


def _print_summary(result) -> None:
    metrics = result.metrics
    methods = metrics.get("methods", {})
    logistic = methods.get("logistic", {})
    ridge = methods.get("ridge", {})
    majority = methods.get("majority", {})
    daily = metrics.get("daily", {})
    daily_ridge = daily.get("methods", {}).get("ridge", {})
    counts = result.manifest["counts"]

    print()
    print(f"{PROJECT_NAME} v{VERSION} - {AUTHOR_EMAIL}")
    print(f"label      : {result.manifest['data_label']}")
    print(f"window     : {result.manifest['window']}")
    print(f"cost       : ${result.manifest.get('cost_usd', 0.0):.2f} (public sources)")
    print(
        "dataset    : "
        f"{counts['posts']} posts | {counts['news']} news | "
        f"{counts['bars']} bars | {counts['feature_rows']} feature rows"
    )
    print(
        "by source  : "
        + " | ".join(f"{name} {count}" for name, count in result.manifest["posts_by_source"].items())
    )
    print(
        "validation : "
        f"{counts['splits']} walk-forward splits | {counts['predictions']} bar predictions | "
        f"{counts['daily_predictions']} daily predictions"
    )
    if logistic:
        print(
            "logistic   : "
            f"direction acc {logistic['accuracy'] * 100:.1f}% | "
            f"balanced {logistic['balanced_accuracy'] * 100:.1f}% | "
            f"95% CI {logistic['ci_low'] * 100:.1f}-{logistic['ci_high'] * 100:.1f}%"
        )
    if majority:
        print(f"baseline   : majority-class acc {majority['accuracy'] * 100:.1f}%")
    if ridge:
        print(f"ridge      : MAE {ridge['mae']:.5f} | Spearman IC {ridge['ic']:+.3f}")
    if daily_ridge:
        print(
            "next day   : "
            f"direction acc {daily_ridge['accuracy'] * 100:.1f}% over {daily['n']} rows"
        )
    ablation = metrics.get("ablation") or {}
    if ablation:
        parts = []
        for key, label in (("price_only", "price"), ("sentiment_only", "sentiment"), ("both", "both")):
            ridge_block = (ablation.get(key) or {}).get("ridge") or {}
            if ridge_block:
                parts.append(f"{label} {ridge_block['accuracy'] * 100:.1f}%")
        if parts:
            print("ablation   : " + " | ".join(parts) + " (ridge, same splits)")
    print(f"report     : {result.report_path}")
    print(f"tickers    : {result.report_path.parent / 'tickers.csv'}")
    print(f"metrics    : {result.metrics_path}")


def _doctor(*, probe: bool) -> int:
    print(f"{PROJECT_NAME} v{VERSION}")
    print(f"python      : {sys.version.split()[0]}")
    root = project_root()
    print(f"project root: {root}")

    try:
        config = load_config(root)
    except Exception as exc:  # noqa: BLE001 - doctor reports, does not raise
        print(f"config      : FAIL - {exc}")
        return 1
    print(f"assets      : {len(config.assets)} across {', '.join(config.exchanges)}")
    print(f"bar minutes : {config.bar_minutes} | seed {config.seed}")

    free_cfg = config.sources.get("free", {})
    print(f"lihkg       : public api_v2 | max {free_cfg.get('lihkg', {}).get('maxThreads', 24)} threads")
    print(
        "naver       : public front-api | "
        f"{free_cfg.get('naver', {}).get('maxPages', 3)} pages x "
        f"{free_cfg.get('naver', {}).get('pageSize', 30)} posts"
    )
    print(
        "telegram    : "
        + ", ".join(f"@{name}" for name in free_cfg.get("telegram", {}).get("channels", []))
    )
    print("news        : Yahoo Finance RSS, Google News RSS fallback")
    print("prices      : Yahoo chart v8 (query2 -> query1)")

    total, plan = free.cost_plan(config)
    for entry in plan:
        print(
            f"cost {entry['source']:<8}: {entry['items']:>4} items | est ${entry['estimate_usd']:.2f}"
            f" ({entry['price_note']})"
        )
    print(f"cost total  : ${total:.2f} - no key, no account, no spend")
    print("keys needed : none")

    if probe:
        print()
        print("reachability probe:")
        for check in free.probe(config):
            mark = "OK  " if check["ok"] else "FAIL"
            print(f"  {mark} {check['source']:<9} {check['detail']}")

    out_dir = root / "out"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        probe_file = out_dir / ".write-probe"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink()
        print(f"out dir     : writable ({out_dir})")
    except OSError as exc:
        print(f"out dir     : FAIL - {exc}")

    print("live mode   : ready (free public sources)")
    return 0


def _selftest() -> int:
    root = Path(__file__).resolve().parents[2]
    suite = unittest.TestLoader().discover(str(root / "tests"), top_level_dir=str(root))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hengagent",
        description=(
            "CWT HengSeng sentiment agent: social + news features, "
            "walk-forward next-bar and next-day prediction, HTML report."
        ),
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")

    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="run the deterministic offline fixture")
    demo.add_argument("--days", type=int, default=DEMO_DAYS, help=f"business days (default {DEMO_DAYS})")
    demo.add_argument("--out", default="out", help="artifact directory (default: out)")

    live = sub.add_parser("run", help="run against free public sources (no keys)")
    live.add_argument("--days", type=int, default=10, help="lookback days (default 10)")
    live.add_argument("--out", default="out", help="artifact directory (default: out)")

    doctor = sub.add_parser("doctor", help="check config, sources, cost and output dir")
    doctor.add_argument("--probe", action="store_true", help="make one live request per source")
    sub.add_parser("selftest", help="run the unit test suite")
    return parser


def main(argv: list[str] | None = None) -> int:
    harden_console()
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)

    try:
        if args.command == "demo":
            config = load_config()
            result = run_pipeline(config, mode="demo", out_dir=Path(args.out), days=args.days)
            _print_summary(result)
            return 0

        if args.command == "run":
            config = load_config()
            result = run_pipeline(config, mode="live", out_dir=Path(args.out), days=args.days)
            _print_summary(result)
            return 0

        if args.command == "doctor":
            return _doctor(probe=args.probe)

        if args.command == "selftest":
            return _selftest()

    except Exception as exc:  # noqa: BLE001 - CLI boundary
        if args.verbose:
            LOG.exception("run failed")
        else:
            LOG.error("%s", exc)
        return 1

    LOG.error("unknown command: %s", args.command)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
