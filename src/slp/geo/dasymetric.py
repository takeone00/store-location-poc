"""행정동(또는 시군) 값 → H3 셀 안분 (Dasymetric mapping, PRD F2).

가중치(인구·세대 등) 비례로 나누고, 단위별 합계를 보존한다. 가중치 합이 0인 단위는 균등 분배한다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def allocate(unit_values: pd.Series, cell_unit: pd.Series, cell_weight: pd.Series) -> pd.Series:
    """unit_values: 단위별 값 (index=unit), cell_unit: 셀별 소속 단위 (index=h3_id),
    cell_weight: 셀별 가중치 (index=h3_id). 반환: 셀별 안분값 (index=h3_id).
    """
    df = pd.DataFrame({"unit": cell_unit, "w": cell_weight.reindex(cell_unit.index).fillna(0.0).clip(lower=0)})
    wsum = df.groupby("unit")["w"].transform("sum")
    n = df.groupby("unit")["w"].transform("size")
    share = np.where(wsum > 0, df["w"] / wsum.replace(0, np.nan), 1.0 / n)
    val = df["unit"].map(unit_values).fillna(0.0)
    return pd.Series(val.to_numpy() * share, index=df.index, name=unit_values.name)


def allocate_wide(unit_wide: pd.DataFrame, cell_unit: pd.Series, cell_weight: pd.Series) -> pd.DataFrame:
    """unit_wide: 단위 × 기간 행렬 → 셀 × 기간 (같은 가중치로 모든 기간 안분)."""
    df = pd.DataFrame({"unit": cell_unit, "w": cell_weight.reindex(cell_unit.index).fillna(0.0).clip(lower=0)})
    wsum = df.groupby("unit")["w"].transform("sum")
    n = df.groupby("unit")["w"].transform("size")
    share = np.where(wsum > 0, df["w"] / wsum.replace(0, np.nan), 1.0 / n)
    vals = unit_wide.reindex(df["unit"]).fillna(0.0).to_numpy()
    return pd.DataFrame(vals * share[:, None], index=df.index, columns=unit_wide.columns)
