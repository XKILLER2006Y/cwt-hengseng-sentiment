#!/usr/bin/env python3
"""Secret scan for the repository. Stdlib only.

    python tools/secret_scan.py            # working tree
    python tools/secret_scan.py --history  # also every reachable git blob

Exit code 1 on any finding. Patterns are deliberately narrow: a hit means a
credential-shaped string, not a random long word. High-entropy review runs on
source/config files only and skips URLs, hex digests and CSS colours.
"""

from __future__ import annotations

import argparse
import math
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SKIP_DIRS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    "out",
}
TEXT_SUFFIXES = {
    ".py",
    ".json",
    ".md",
    ".txt",
    ".yml",
    ".yaml",
    ".toml",
    ".sh",
    ".cfg",
    ".ini",
    ".example",
    "",
}
PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("apify token", re.compile(r"apify_api_[A-Za-z0-9]{10,}")),
    ("exa key", re.compile(r"\bexa_[A-Za-z0-9]{16,}")),
    ("openai-style key", re.compile(r"\bsk-[A-Za-z0-9]{20,}")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}")),
    ("github token", re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}")),
    ("slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("aws key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)
# A literal assignment, not an empty placeholder: APIFY_TOKEN=apify_api_...
ASSIGNMENT = re.compile(r"(?i)\b(?:APIFY_TOKEN|EXA_API_KEY|LLM_API_KEY)\s*=\s*['\"]?([^'\"\s#]{8,})")
SAFE_ASSIGNED = {"", "...", "changeme", "<token>", "apify_api_...", "exa_...", "sk-..."}


def _text_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.suffix not in TEXT_SUFFIXES:
            continue
        try:
            if path.stat().st_size > 2_000_000:
                continue
        except OSError:
            continue
        files.append(rel)
    return files


def _entropy(value: str) -> float:
    if not value:
        return 0.0
    counts: dict[str, int] = {}
    for char in value:
        counts[char] = counts.get(char, 0) + 1
    total = len(value)
    return -sum((count / total) * math.log2(count / total) for count in counts.values())


def _high_entropy(line: str) -> str | None:
    """Flag long mixed-case alphanumeric runs only. URLs, paths, hex skipped."""
    if "http://" in line or "https://" in line:
        return None
    for token in re.findall(r"[A-Za-z0-9_\-]{40,}", line):
        if token.islower() or token.isupper() or token.isdigit():
            continue
        if re.fullmatch(r"[0-9a-fA-F]{40,}", token):
            continue
        if re.fullmatch(r"[A-Za-z]+", token):
            continue
        if _entropy(token) >= 4.6:
            return token
    return None


def scan_text(name: str, text: str) -> list[str]:
    findings: list[str] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if len(line) > 4000:
            continue
        for label, pattern in PATTERNS:
            if pattern.search(line):
                findings.append(f"{name}:{line_no}: {label}")
        match = ASSIGNMENT.search(line)
        if match and match.group(1).strip() not in SAFE_ASSIGNED:
            findings.append(f"{name}:{line_no}: literal credential assignment")
        token = _high_entropy(line)
        if token:
            findings.append(f"{name}:{line_no}: high-entropy string ({len(token)} chars)")
    return findings


def scan_tree(root: Path) -> list[str]:
    findings: list[str] = []
    for rel in _text_files(root):
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            findings.append(f"{rel}: unreadable ({exc})")
            continue
        findings.extend(scan_text(str(rel), text))
    return findings


def scan_history(root: Path) -> list[str]:
    if not (root / ".git").exists():
        return []
    try:
        names = subprocess.run(
            ["git", "-C", str(root), "rev-list", "--objects", "--all"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        return ["git history: could not enumerate objects"]
    findings: list[str] = []
    for entry in names:
        parts = entry.split(maxsplit=1)
        if len(parts) != 2:
            continue
        sha, path = parts
        try:
            blob = subprocess.run(
                ["git", "-C", str(root), "cat-file", "-p", sha],
                check=True,
                capture_output=True,
            ).stdout
        except (OSError, subprocess.CalledProcessError):
            continue
        if b"\x00" in blob[:4096]:
            continue
        findings.extend(scan_text(f"git:{path}", blob.decode("utf-8", "replace")))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan the working tree for leaked secrets.")
    parser.add_argument("--history", action="store_true", help="also scan every reachable git blob")
    parser.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    root = Path(args.root)
    findings = scan_tree(root)
    if args.history:
        findings.extend(scan_history(root))

    if findings:
        print(f"FAIL: {len(findings)} finding(s)")
        for finding in findings:
            print(f"  {finding}")
        return 1
    print(f"OK: no secrets in {len(_text_files(root))} files" + (" (history included)" if args.history else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
