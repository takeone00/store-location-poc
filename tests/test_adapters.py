import pandas as pd
import pytest

from slp.adapters.base import SchemaError, validate
from slp.adapters.production_mock import (
    CardVendorAdapter,
    MembershipTradeAreaAdapter,
    StoreSalesAdapter,
    TelcoFootfallAdapter,
    mock_feature,
    mock_membership,
    mock_store_sales,
)
from slp.adapters.registry import get_adapter
from slp.config import Settings, load_yaml
from slp.models.store_direct import lambda_from_membership, train_store_direct


def _settings(region="nationwide"):
    raw = load_yaml("sources.yaml")
    raw["region"] = region
    return Settings(raw=raw)


def test_schema_validation():
    with pytest.raises(SchemaError):
        validate(pd.DataFrame({"a": [1]}), ["a", "b"], "x")


def test_registry_reads_config():
    st = _settings("gyeonggi")
    a = get_adapter(st.adapters["target"]["demand"], st)
    assert a.source_id == "S2" and a.unit_type == "adm_dong"
    with pytest.raises(KeyError):
        get_adapter("NoSuchAdapter", st)


def test_production_adapters_require_mock():
    st = _settings()
    for cls in (StoreSalesAdapter, CardVendorAdapter, TelcoFootfallAdapter, MembershipTradeAreaAdapter):
        with pytest.raises(NotImplementedError):
            cls(st).load()


def _mock_world(n=60):
    import numpy as np
    rng = np.random.default_rng(0)
    # 전국 범위 무작위 점포 (지역 하드코딩 없음)
    stores = pd.DataFrame({"store_id": [f"S{i}" for i in range(n)], "category": rng.choice(["SSM", "대형마트"], n),
                           "lat": rng.uniform(34.8, 37.8, n), "lon": rng.uniform(126.5, 129.3, n)})
    import h3
    cells = sorted({c for a, b in zip(stores["lat"], stores["lon"])
                    for c in h3.grid_disk(h3.latlng_to_cell(a, b, 9), 3)})
    return stores, cells


def test_nationwide_store_direct_pipeline_runs_on_mocks():
    """Phase 4.5: region=nationwide + 실전 어댑터 mock으로 점포 직접 학습 경로가 끝까지 돈다."""
    st = _settings("nationwide")
    stores, cells = _mock_world()
    target = StoreSalesAdapter(st, mock=mock_store_sales(stores, ["2025-01", "2025-02", "2025-03"]))
    feats = [CardVendorAdapter(st, mock=mock_feature(cells, "card_spend", "CARD", 1)),
             TelcoFootfallAdapter(st, mock=mock_feature(cells, "footfall", "TELCO", 2))]
    out = train_store_direct(target, feats, res=st.h3_res)
    assert out["n_stores"] == 60 and set(out["features"]) == {"card_spend", "footfall"}
    assert 0 <= out["WAPE"] < 5


def test_membership_lambda_calibration():
    st = _settings()
    m = MembershipTradeAreaAdapter(st, mock=mock_membership(["S1"], lam=1.6)).load()
    assert abs(lambda_from_membership(m) - 1.6) < 1e-6
