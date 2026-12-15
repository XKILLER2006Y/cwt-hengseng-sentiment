"""Project configuration loading."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import Asset
from .util import read_json


def project_root() -> Path:
    override = os.environ.get("HENGAGENT_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


@dataclass
class Config:
    root: Path
    assets: list[Asset]
    sources: dict[str, Any]
    bar_minutes: int
    seed: int

    @property
    def exchanges(self) -> list[str]:
        seen: list[str] = []
        for asset in self.assets:
            if asset.exchange not in seen:
                seen.append(asset.exchange)
        return seen

    @property
    def by_symbol(self) -> dict[str, Asset]:
        return {asset.symbol: asset for asset in self.assets}

    @property
    def by_code(self) -> dict[str, Asset]:
        return {asset.code: asset for asset in self.assets}

    def assets_for(self, exchange: str) -> list[Asset]:
        return [asset for asset in self.assets if asset.exchange == exchange]


def load_config(root: Path | None = None) -> Config:
    base = (root or project_root()).resolve()
    assets_path = base / "config" / "assets.json"
    sources_path = base / "config" / "sources.json"
    raw_assets = read_json(assets_path)
    if not raw_assets or "assets" not in raw_assets:
        raise FileNotFoundError(f"asset table missing or invalid: {assets_path}")
    assets = [Asset.from_dict(item) for item in raw_assets["assets"]]
    if not assets:
        raise ValueError("asset table is empty")
    symbols = [a.symbol for a in assets]
    if len(symbols) != len(set(symbols)):
        raise ValueError("duplicate symbols in asset table")
    sources = read_json(sources_path, default={}) or {}
    prices = sources.get("prices", {}) if isinstance(sources, dict) else {}
    bar_minutes = int(os.environ.get("HENGAGENT_BAR_MINUTES", prices.get("barMinutes", 60)))
    seed = int(os.environ.get("HENGAGENT_SEED", 7))
    return Config(root=base, assets=assets, sources=sources, bar_minutes=bar_minutes, seed=seed)
