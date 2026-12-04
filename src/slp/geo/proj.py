"""간단한 로컬 투영(km). 지역 중심 위도 기준 등장방형 투영이라 시도 단위 거리 계산에 충분하다."""
from __future__ import annotations

import numpy as np

KM_PER_DEG_LAT = 110.574
KM_PER_DEG_LON_EQ = 111.320


def to_xy_km(lat, lon, ref_lat: float = 37.4) -> np.ndarray:
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    x = lon * KM_PER_DEG_LON_EQ * np.cos(np.radians(ref_lat))
    y = lat * KM_PER_DEG_LAT
    return np.column_stack([x, y])


def haversine_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0088 * np.arcsin(np.sqrt(a))
