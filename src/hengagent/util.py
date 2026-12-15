"""Utilities: timezone-safe parsing, JSON/JSONL I/O, HTTP with retry, cache."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

LOG = logging.getLogger("hengagent")
UTC = timezone.utc

_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y.%m.%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d",
    "%Y.%m.%d",
)


def setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def parse_dt(value: Any, default_tz: timezone = UTC) -> datetime:
    """Parse ISO-8601, epoch seconds, or common human formats into aware UTC."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(float(value), tz=UTC)
    else:
        raw = str(value or "").strip()
        if not raw:
            raise ValueError("empty timestamp")
        text = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        dt = None
        if text.isdigit() and len(text) >= 10:
            dt = datetime.fromtimestamp(int(text), tz=UTC)
        else:
            try:
                dt = datetime.fromisoformat(text)
            except ValueError:
                for fmt in _DATE_FORMATS:
                    try:
                        dt = datetime.strptime(text, fmt)
                        break
                    except ValueError:
                        continue
                if dt is None:
                    raise ValueError(f"unparseable timestamp: {raw!r}") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=default_tz)
    return dt.astimezone(UTC)


def utcnow() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return iso(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"not JSON serialisable: {type(value).__name__}")


def write_json(path: Path | str, payload: Any) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=_json_default) + "\n", encoding="utf-8")
    tmp.replace(target)
    return target


def read_json(path: Path | str, default: Any = None) -> Any:
    source = Path(path)
    if not source.exists():
        return default
    return json.loads(source.read_text(encoding="utf-8"))


def write_jsonl(path: Path | str, rows: Iterable[Any]) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    with target.open("w", encoding="utf-8") as handle:
        for row in rows:
            payload = row.to_dict() if hasattr(row, "to_dict") else row
            handle.write(json.dumps(payload, ensure_ascii=False, default=_json_default) + "\n")
    return target


def read_jsonl(path: Path | str) -> list[dict[str, Any]]:
    source = Path(path)
    if not source.exists():
        return []
    rows: list[dict[str, Any]] = []
    with source.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def ensure_dir(path: Path | str) -> Path:
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return target


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def cache_json(cache_dir: Path | str, key: str, producer: Callable[[], Any]) -> Any:
    """Disk cache keyed by a stable string; producer runs only on a miss."""
    path = Path(cache_dir) / f"{sha256_text(key)}.json"
    if path.exists():
        try:
            return read_json(path)
        except (OSError, ValueError):
            LOG.warning("cache corrupted, refetching: %s", path)
    payload = producer()
    write_json(path, payload)
    return payload


def _sleep_backoff(attempt: int, base: float) -> None:
    time.sleep(base * (2 ** attempt))


def http_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: Any = None,
    timeout: float = 90.0,
    retries: int = 3,
    backoff: float = 2.0,
) -> Any:
    """Minimal JSON HTTP client with bounded retries and readable errors."""
    body = None
    request_headers = {"Accept": "application/json"}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    if headers:
        request_headers.update(headers)

    last_error: Exception | None = None
    for attempt in range(retries + 1):
        request = urllib.request.Request(url, data=body, method=method.upper(), headers=request_headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8", "replace")
                return json.loads(raw) if raw.strip() else None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:400]
            last_error = RuntimeError(f"HTTP {exc.code} {url} :: {detail}")
            if exc.code in (408, 425, 429, 500, 502, 503, 504) and attempt < retries:
                _sleep_backoff(attempt, backoff)
                continue
            raise last_error from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = RuntimeError(f"network failure {url} :: {exc}")
            if attempt < retries:
                _sleep_backoff(attempt, backoff)
                continue
            raise last_error from exc
    raise RuntimeError(f"unreachable retry state: {last_error}")


def env(name: str, default: str = "") -> str:
    value = os.environ.get(name, default)
    return value.strip()
