"""FastAPI 백엔드 (web/ 프론트엔드가 쓰는 엔드포인트) 스모크 테스트."""
from conftest import needs_data


@needs_data
def test_api_meta_predict_effect_sites():
    from fastapi.testclient import TestClient

    from slp.api.server import app
    c = TestClient(app)

    m = c.get("/api/meta").json()
    assert m["data_mode"] and len(m["period"]) == 2 and m["events"]
    assert c.get("/").status_code == 200                      # web/index.html 서빙

    q = {"lat": 37.27, "lon": 127.03, "radii": [1, 2, 3], "category": "SSM", "area": 1200, "brand": m["brands"][0]}
    r = c.post("/api/predict", json=q).json()
    s = r["sales_m"]
    assert s["p10"] <= s["p50"] <= s["p90"]
    assert r["summary"]["cols"] == ["1차", "2차", "3차"]
    assert r["open_days"] == 28 and abs(r["sales_d"]["p50"] * 28 - s["p50"]) < 1     # 일매출 = 월매출 ÷ 영업일 28일
    assert c.get("/api/layers/dongs", headers={"Accept-Encoding": "gzip"}).headers.get("content-encoding") == "gzip"
    assert r["meta"]["data_period"] and r["meta"]["training_scope"]   # 기간·학습 범위 항상 표시

    poly = {**q, "polygon": [[37.26, 127.02], [37.26, 127.04], [37.28, 127.04], [37.28, 127.02]]}
    assert c.post("/api/predict", json=poly).status_code == 200

    e = c.post("/api/effect", json={"event_id": m["events"][0]["event_id"]}).json()
    assert "did" in e and "synth" in e and e["caveats"]

    sid = c.post("/api/sites", json={**q, "name": "test-site", "memo": ""}).json()["site_id"]
    assert any(x["site_id"] == sid for x in c.get("/api/sites").json())
    assert c.delete(f"/api/sites/{sid}").status_code == 200
