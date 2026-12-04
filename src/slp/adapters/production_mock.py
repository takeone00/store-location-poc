"""실전 전환용 어댑터 자리 (PRD F6, 부록 B). 인터페이스와 mock 데이터만 있다.

회사 내부 데이터는 이 PoC에서 절대 쓰지 않는다. mock_from_* 함수는 합성 데이터에서 가짜 값을 만든다.
실전에서는 _load()만 사내 데이터 조회로 바꾸면 코어 코드는 그대로 돈다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from slp.adapters.base import FeatureAdapter, ReferenceAdapter, TargetAdapter


class StoreSalesAdapter(TargetAdapter):
    """자사 점포 × 월 매출 (실전 Y). mock: 합성 점포에 무작위 매출."""
    source_id = "POS(mock)"
    unit_type = "store"

    def __init__(self, settings, mock: pd.DataFrame | None = None):
        super().__init__(settings)
        self._mock = mock

    def _load(self) -> pd.DataFrame:
        if self._mock is None:
            raise NotImplementedError("실전 구현 자리: 사내 POS 매출 조회로 교체. PoC에서는 mock만 지원.")
        return self._mock


class CardVendorAdapter(FeatureAdapter):
    """카드사 행정동·그리드 소비 (실전 구매 데이터). mock만."""
    source_id = "CARD(mock)"

    def __init__(self, settings, mock: pd.DataFrame | None = None):
        super().__init__(settings)
        self._mock = mock

    def _load(self) -> pd.DataFrame:
        if self._mock is None:
            raise NotImplementedError("실전 구현 자리: 카드사 데이터 적재 테이블 조회로 교체.")
        return self._mock


class TelcoFootfallAdapter(FeatureAdapter):
    """통신사 유동·거주·직장인구. mock만."""
    source_id = "TELCO(mock)"

    def __init__(self, settings, mock: pd.DataFrame | None = None):
        super().__init__(settings)
        self._mock = mock

    def _load(self) -> pd.DataFrame:
        if self._mock is None:
            raise NotImplementedError("실전 구현 자리: 통신사 유동인구 조회로 교체.")
        return self._mock


class MembershipTradeAreaAdapter(ReferenceAdapter):
    """자사 멤버십 주소 기반 실측 상권: 점포별 고객 거리 분포 (store_id, dist_km_bin, customer_share). mock만."""
    source_id = "MEMBERSHIP(mock)"
    columns = ["store_id", "dist_km", "customer_share"]

    def __init__(self, settings, mock: pd.DataFrame | None = None):
        super().__init__(settings)
        self._mock = mock

    def _load(self):
        if self._mock is None:
            raise NotImplementedError("실전 구현 자리: 멤버십 주소 → 점포 거리 분포 (가명처리 후).")
        return self._mock


# ── mock 생성기 (합성 데이터 기반) ─────────────────────────────────────

def mock_store_sales(stores: pd.DataFrame, months: list[str], seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    base = {"대형마트": 5e9, "SSM": 1.2e9, "식자재마트": 8e8, "슈퍼": 2e8, "편의점": 5e7}
    rows = []
    for _, s in stores.iterrows():
        b = base.get(s["category"], 1e8) * np.exp(rng.normal(0, 0.3))
        for m in months:
            amt = b * np.exp(rng.normal(0, 0.05))
            rows.append((s["store_id"], "store", m, "M", "POS", amt, int(amt / 25_000), s["lat"], s["lon"]))
    return pd.DataFrame(rows, columns=["unit_id", "unit_type", "period", "period_type", "industry_cd",
                                       "sales_amt", "txn_cnt", "lat", "lon"])


def mock_feature(h3_ids: list[str], feature_name: str, source: str, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"h3_id": h3_ids, "period": "latest", "feature_name": feature_name,
                         "value": rng.lognormal(5, 1, len(h3_ids)), "source": source})


def mock_membership(store_ids: list[str], seed: int = 0, lam: float = 1.6) -> pd.DataFrame:
    """거리 구간별 고객 비중. 거리감쇠 λ를 알고 있는 분포로 만들어 보정 로직을 검증한다."""
    bins = np.arange(0.25, 8.0, 0.5)
    rows = []
    for sid in store_ids:
        w = (2 * np.pi * bins) * bins ** (-lam)
        w /= w.sum()
        rows += [(sid, float(b), float(x)) for b, x in zip(bins, w)]
    return pd.DataFrame(rows, columns=["store_id", "dist_km", "customer_share"])
