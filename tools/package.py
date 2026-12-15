#!/usr/bin/env python3
"""Build the release zip. Stdlib only, deterministic timestamps, stable order.

    python tools/package.py                 # ../cwt-hengseng-sentiment.zip
    python tools/package.py --out /path.zip
"""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {
    "__pycache__",
    ".git",
    ".venv",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    "out",
    "out-live",
}
SKIP_SUFFIXES = {".pyc", ".pyo", ".zip", ".log"}
SKIP_NAMES = {".env", ".DS_Store"}
STAMP = (2026, 12, 11, 0, 0, 0)


def collect(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.suffix in SKIP_SUFFIXES or path.name in SKIP_NAMES:
            continue
        files.append(rel)
    return files


def build(root: Path, target: Path) -> tuple[Path, list[Path]]:
    files = collect(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for rel in files:
            info = zipfile.ZipInfo(filename=f"{root.name}/{rel.as_posix()}", date_time=STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, (root / rel).read_bytes())
    return target, files


def main() -> int:
    parser = argparse.ArgumentParser(description="Package the CWT HengSeng project.")
    parser.add_argument("--out", default=str(ROOT.parent / f"{ROOT.name}.zip"))
    args = parser.parse_args()

    from secret_scan import scan_tree

    findings = scan_tree(ROOT)
    if findings:
        print(f"FAIL: refusing to package — {len(findings)} secret finding(s)")
        for finding in findings:
            print(f"  {finding}")
        return 1

    target, files = build(ROOT, Path(args.out))
    size = target.stat().st_size
    print(f"{len(files)} files · {size / 1024:.1f} KB")
    print(f"archive: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
