"""경기도 PoC 어댑터. data_mode에 따라 합성 데이터 파일 또는 실데이터 파일을 읽는다.

data_mode=synthetic: data/raw/synthetic/gyeonggi/*.parquet (slp-generate 결과)
data_mode=public   : Phase 0에서 받은 원본을 같은 파일명 규칙으로 data/raw/public/gyeonggi/ 에 두고,
                     컬럼 매핑만 각 _load()에 추가한다. (아직 미구현 → 명확한 에러)
"""
from __future__ import annotations

import geopandas as gpd
import pandas as pd

from slp.adapters.base import (
    STORE_COLUMNS,
    FeatureAdapter,
    ReferenceAdapter,
    TargetAdapter,
)


class _FileMixin:
    def _read(self, name: str) -> pd.DataFrame:
        if self.settings.data_mode not in ("synthetic", "public"):
            raise ValueError(f"unknown data_mode {self.settings.data_mode}")
        path = self.settings.raw_dir / f"{name}.parquet"
        if not path.exists():
            hint = "uv run slp-generate" if self.settings.data_mode == "synthetic" else "docs/data_sources.md 참고"
            raise FileNotFoundError(f"{path} 없음. ({hint})")
        if name.startswith("g2_"):
            return gpd.read_parquet(path)
        return pd.read_parquet(path)


class GyeonggiDongSalesAdapter(_FileMixin, TargetAdapter):
    source_id = "S2"
    description = "경기도_데이터분석 카드매출 행정동 집계 (행정동 × 월 × 업종)"
    unit_type = "adm_dong"

    def _load(self) -> pd.DataFrame:
        df = self._read("s2_dong_card_sales")
        return pd.DataFrame({
            "unit_id": df["adm_cd"], "unit_type": "adm_dong", "period": df["yyyymm"], "period_type": "M",
            "industry_cd": df["industry_cd"], "sales_amt": df["sales_amt"].astype(float),
            "txn_cnt": pd.NA, "lat": pd.NA, "lon": pd.NA,
        })


class GyeonggiTradeAreaAdapter(_FileMixin, TargetAdapter):
    source_id = "S1"
    description = "경기도 발달골목상권 추정매출 (상권 × 분기, 소형 슈퍼 업종)"
    unit_type = "trade_area"

    def _load(self) -> pd.DataFrame:
        df = self._read("s1_trade_area_sales")
        return pd.DataFrame({
            "unit_id": df["ta_id"], "unit_type": "trade_area", "period": df["yyyyq"], "period_type": "Q",
            "industry_cd": df["ksic_cd"], "sales_amt": df["sales_amt"].astype(float),
            "txn_cnt": df["sales_cnt"].astype("Int64"), "lat": pd.NA, "lon": pd.NA,
        })

    def areas(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        return self._read("g1_trade_area"), self._read("g1_trade_area_cells")


class SgisPopulationAdapter(_FileMixin, FeatureAdapter):
    source_id = "G4"
    description = "SGIS 집계구 인구·가구 → H3"

    def _load(self) -> pd.DataFrame:
        df = self._read("g4_h3_population")
        long = df.melt(id_vars="h3_id", var_name="feature_name", value_name="value")
        return long.assign(period="latest", source=self.source_id)


class SgisBusinessAdapter(_FileMixin, FeatureAdapter):
    source_id = "G4b"
    description = "SGIS 사업체 수·종사자 수 → H3"

    def _load(self) -> pd.DataFrame:
        df = self._read("g4_h3_business")
        long = df.melt(id_vars="h3_id", var_name="feature_name", value_name="value")
        return long.assign(period="latest", source=self.source_id)


class AptPriceAdapter(_FileMixin, FeatureAdapter):
    source_id = "G5"
    description = "아파트 실거래 중위가격 (연도별) → H3"

    def _load(self) -> pd.DataFrame:
        df = self._read("g5_apt_price")
        return pd.DataFrame({"h3_id": df["h3_id"], "period": df["year"].astype(str),
                             "feature_name": "apt_price_median", "value": df["apt_price_median"],
                             "source": self.source_id})


class AdminDongBoundaryAdapter(_FileMixin, ReferenceAdapter):
    source_id = "G2"
    columns = ["adm_cd", "adm_nm", "sigungu_cd", "sigungu_nm", "geometry"]

    def _load(self):
        return self._read("g2_admin_dong")


class StoreMasterAdapter(_FileMixin, ReferenceAdapter):
    source_id = "G3+G6"
    columns = STORE_COLUMNS

    def _load(self):
        return self._read("g6_g3_stores")


class AptComplexAdapter(_FileMixin, ReferenceAdapter):
    source_id = "G8"
    columns = ["complex_id", "name", "households", "approval_dt", "lat", "lon"]

    def _load(self):
        return self._read("g8_apt_complex")


class DongPopulationAdapter(_FileMixin, ReferenceAdapter):
    source_id = "G10"
    columns = ["adm_cd", "yyyymm", "households", "population"]

    def _load(self):
        return self._read("g10_dong_population")


class GyeonggiCardPatternAdapter(_FileMixin, ReferenceAdapter):
    source_id = "S3"
    columns = ["adm_cd", "yyyymm", "industry_cd", "dim", "bucket", "sales_amt", "sales_cnt"]

    def _load(self):
        return self._read("s3_dong_card_pattern")


class ZoningAdapter(_FileMixin, ReferenceAdapter):
    source_id = "G7"
    columns = ["h3_id", "zoning"]

    def _load(self):
        return self._read("g7_zoning")
