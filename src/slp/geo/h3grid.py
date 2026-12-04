"""H3 변환 유틸 (PRD 5장: 공간 단위는 H3 res 9로 통일)."""
from __future__ import annotations

import h3
import numpy as np
from shapely.geometry import MultiPolygon, Polygon, mapping


def polygon_to_cells(geom, res: int) -> list[str]:
    """(Multi)Polygon(경도, 위도) → 중심점이 안에 들어가는 H3 셀 목록."""
    polys = list(geom.geoms) if isinstance(geom, MultiPolygon) else [geom]
    out: set[str] = set()
    for p in polys:
        if p.is_empty:
            continue
        out.update(h3.geo_to_cells(mapping(p), res))
    return sorted(out)


def cell_polygon(cell: str) -> Polygon:
    return Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(cell)])


def cells_latlng(cells) -> np.ndarray:
    return np.array([h3.cell_to_latlng(c) for c in cells]) if len(cells) else np.empty((0, 2))


def latlng_to_cell(lat: float, lon: float, res: int) -> str:
    return h3.latlng_to_cell(lat, lon, res)


def parent(cells, res: int) -> list[str]:
    return [h3.cell_to_parent(c, res) for c in cells]
