"""합성 데이터 전체 파이프라인 위에서 앱 핵심 경로 확인 (Phase 2 완료 기준: 클릭 → 결과 3초 이내)."""
import duckdb
import numpy as np
from conftest import needs_data

from slp.config import DB_PATH


@needs_data
def test_prediction_under_3_seconds_and_consistent():
    from slp.features.site import AreaSpec, SpatialContext
    from slp.models.predict import Predictor
    p = Predictor(SpatialContext.load())
    r = p.predict(AreaSpec(37.27, 127.03), "SSM", 1200, own_brand="새봄SSM")
    s = r["sales_m"]
    assert s["p10"] <= s["p50"] <= s["p90"]
    assert r["meta"]["elapsed_sec"] < 3.0
    assert set(r["summary"]["summary"].columns) == {"1차", "2차", "3차"}
    assert abs(np.log(r["analog"]["p50"] / s["p50"])) < 1.0        # 방법 간 크기 수준 일치
    assert np.isclose(r["huff"]["net_gain"], r["huff"]["new_sales"] - r["huff"]["own_cannibal"])
    assert abs(r["profile"]["hour"].sum() - 1) < 1e-9


@needs_data
def test_dasymetric_sum_in_db():
    con = duckdb.connect(str(DB_PATH), read_only=True)
    d = con.execute("""
        WITH a AS (SELECT adm_cd, SUM(dong_sales_alloc_m) s FROM dim_h3 GROUP BY 1),
             o AS (SELECT adm_cd, AVG(m) s FROM (SELECT adm_cd, yyyymm, SUM(sales_amt) m FROM fact_dong_sales
                   WHERE industry_cd IN ('R01','R02') GROUP BY 1,2)
                   WHERE yyyymm >= (SELECT MAX(yyyymm) FROM fact_dong_sales) [:4] || '-01' GROUP BY 1)
        SELECT MAX(ABS(a.s - o.s) / NULLIF(o.s, 0)) FROM a JOIN o USING(adm_cd)""").fetchone()[0]
    con.close()
    assert d is None or d < 1e-6
