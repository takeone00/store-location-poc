"""설정 로더. 지역·어댑터·경로는 전부 여기서 읽는다 (하드코딩 금지)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
DB_PATH = PROCESSED_DIR / "slp.duckdb"
MODEL_DIR = PROCESSED_DIR / "models"

load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    raw: dict

    @property
    def region(self) -> str:
        return self.raw["region"]

    @property
    def region_info(self) -> dict:
        return self.raw["regions"][self.region]

    @property
    def data_mode(self) -> str:
        return self.raw.get("data_mode", "synthetic")

    @property
    def h3_res(self) -> int:
        return int(self.raw.get("h3_resolution", 9))

    @property
    def adapters(self) -> dict:
        return self.raw["adapters"]

    @property
    def grocery_codes(self) -> list[str]:
        return list(self.raw["industry"]["grocery_codes"])

    @property
    def industry_names(self) -> dict:
        return dict(self.raw["industry"]["codes"])

    def section(self, name: str) -> dict:
        return dict(self.raw.get(name, {}))

    @property
    def raw_dir(self) -> Path:
        return RAW_DIR / self.data_mode / self.region


def load_yaml(name: str) -> dict:
    with open(CONFIG_DIR / name, encoding="utf-8") as f:
        return yaml.safe_load(f)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    raw = load_yaml("sources.yaml")
    override = os.getenv("SLP_REGION")
    if override:
        raw["region"] = override
    return Settings(raw=raw)


@lru_cache(maxsize=1)
def trend_rules() -> dict:
    return load_yaml("trend_rules.yaml")


def env(key: str, default: str | None = None) -> str | None:
    return os.getenv(key, default)
