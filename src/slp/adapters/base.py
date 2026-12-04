"""어댑터 인터페이스 (PRD F6).

코어 모듈은 이 인터페이스의 '표준 스키마'만 안다. 소스(경기 공공데이터, 자사 POS, 카드사 등)는 몰라야 한다.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd

# TargetAdapter 표준 스키마
TARGET_COLUMNS = ["unit_id", "unit_type", "period", "period_type", "industry_cd", "sales_amt", "txn_cnt",
                  "lat", "lon"]
TARGET_UNIT_TYPES = {"store", "adm_dong", "trade_area"}
# FeatureAdapter 표준 스키마 (long format)
FEATURE_COLUMNS = ["h3_id", "period", "feature_name", "value", "source"]
# StoreMaster 표준 스키마
STORE_COLUMNS = ["store_id", "name", "brand", "category", "floor_area_m2", "lat", "lon", "open_dt", "close_dt",
                 "source"]


class SchemaError(ValueError):
    pass


def validate(df: pd.DataFrame, columns: list[str], name: str) -> pd.DataFrame:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise SchemaError(f"{name}: 표준 스키마 컬럼 누락 {missing}")
    return df[columns]


class BaseAdapter(ABC):
    source_id: str = ""      # PRD 소스 ID (S1, S2, G3 ...)
    description: str = ""

    def __init__(self, settings):
        self.settings = settings


class TargetAdapter(BaseAdapter):
    """출력: (unit_id, unit_type[store|adm_dong|trade_area], period, period_type[M|Q],
    industry_cd, sales_amt, txn_cnt(nullable), lat, lon(nullable))"""
    unit_type: str = "adm_dong"

    @abstractmethod
    def _load(self) -> pd.DataFrame: ...

    def load(self) -> pd.DataFrame:
        df = validate(self._load(), TARGET_COLUMNS, type(self).__name__)
        bad = set(df["unit_type"].unique()) - TARGET_UNIT_TYPES
        if bad:
            raise SchemaError(f"unknown unit_type {bad}")
        return df


class FeatureAdapter(BaseAdapter):
    """출력: H3 셀 × 기간 × 피처 long format (h3_id, period, feature_name, value, source)"""

    @abstractmethod
    def _load(self) -> pd.DataFrame: ...

    def load(self) -> pd.DataFrame:
        return validate(self._load(), FEATURE_COLUMNS, type(self).__name__)


class ReferenceAdapter(BaseAdapter):
    """경계·점포·단지 등 참조 테이블. 스키마는 하위 클래스가 정의."""
    columns: list[str] = []

    @abstractmethod
    def _load(self): ...

    def load(self):
        df = self._load()
        if self.columns:
            validate(df, self.columns, type(self).__name__)
        return df
