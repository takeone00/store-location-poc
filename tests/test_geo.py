import h3
import numpy as np
import pandas as pd
from shapely.geometry import Polygon

from slp.features.site import AreaSpec
from slp.geo.dasymetric import allocate, allocate_wide
from slp.geo.h3grid import cell_polygon, polygon_to_cells
from slp.geo.proj import haversine_km, to_xy_km


def test_polygon_to_cells_roundtrip():
    c = h3.latlng_to_cell(37.27, 127.03, 9)
    disk = h3.grid_disk(c, 2)
    from shapely.ops import unary_union
    poly = unary_union([cell_polygon(x) for x in disk])
    assert set(polygon_to_cells(poly, 9)) == set(disk)


def test_dasymetric_preserves_sums():
    cell_unit = pd.Series(["A", "A", "A", "B", "B", "C"], index=list("123456"))
    w = pd.Series([1, 2, 3, 0, 0, 5], index=list("123456"), dtype=float)
    vals = pd.Series({"A": 600.0, "B": 10.0, "C": 7.0})
    out = allocate(vals, cell_unit, w)
    assert np.isclose(out.groupby(cell_unit).sum()["A"], 600)
    assert np.isclose(out["1"], 100) and np.isclose(out["3"], 300)
    assert np.isclose(out["4"], 5) and np.isclose(out["5"], 5)       # 가중치 0 → 균등
    wide = allocate_wide(pd.DataFrame({"m1": vals, "m2": vals * 2}), cell_unit, w)
    assert np.allclose(wide.groupby(cell_unit).sum()["m2"].to_numpy(), (vals * 2).to_numpy())


def test_projection_distance_close_to_haversine():
    xy = to_xy_km([37.2, 37.3], [127.0, 127.1])
    d_xy = np.hypot(*(xy[1] - xy[0]))
    d_h = haversine_km(37.2, 127.0, 37.3, 127.1)
    assert abs(d_xy - d_h) / d_h < 0.01


def test_area_tiers_radius_and_polygon():
    spec = AreaSpec(37.3, 127.0, (1, 2, 3))
    pts = to_xy_km([37.3, 37.3 + 1.5 / 110.574, 37.3 + 2.5 / 110.574, 37.3 + 4 / 110.574], [127.0] * 4)
    assert list(spec.tiers(pts, 37.4)) == [1, 2, 3, 0]
    sq = [(37.29, 126.99), (37.29, 127.01), (37.31, 127.01), (37.31, 126.99)]
    ps = AreaSpec(37.3, 127.0, polygon=sq)
    pts = to_xy_km([37.3, 37.31 + 0.5 / 110.574, 37.31 + 1.5 / 110.574, 37.31 + 3 / 110.574], [127.0] * 4)
    assert list(ps.tiers(pts, 37.4)) == [1, 2, 3, 0]
    assert Polygon([(b, a) for a, b in sq]).is_valid
