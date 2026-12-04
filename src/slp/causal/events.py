"""이벤트(대형마트·SSM 개점/폐점) → 처치군·대조군 패널 구성 (PRD F4).

처치군: 이벤트 점포 반경 treat_radius 안 행정동 (중심점 기준) + 점포 소재 행정동.
대조군: 반경 control_buffer 밖, 그리고 같은 기간(±pre/post) 다른 이벤트의 control_buffer 밖인 행정동 중
        사전기간 추세가 처치군과 가장 비슷한 상위 N개 (정규화 시계열 RMSE).
결과변수: 행정동 × 월 마트·슈퍼 카드매출 (S2, 가맹점 소재지 기준).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from slp.geo.proj import haversine_km


def build_panel(event: pd.Series, dongs: pd.DataFrame, dong_sales: pd.DataFrame, all_events: pd.DataFrame,
                treat_radius: float = 2.0, control_buffer: float = 5.0, pre: int = 12, post: int = 12,
                n_controls: int = 30, host_only: bool = False) -> dict:
    """event: (event_id, store_id, event_type, event_dt, lat, lon, adm_cd)."""
    ev_m = pd.Period(event["event_dt"], "M")
    months = [(ev_m + k).strftime("%Y-%m") for k in range(-pre, post + 1)]
    months = [m for m in months if m in dong_sales.columns]
    if len(months) < pre + 4:
        raise ValueError("이벤트 전후 기간이 데이터 범위를 벗어남")
    d = haversine_km(dongs["lat"].to_numpy(), dongs["lon"].to_numpy(), event["lat"], event["lon"])
    treated = {event["adm_cd"]} if host_only else set(dongs["adm_cd"][d <= treat_radius]) | {event["adm_cd"]}
    # 다른 이벤트 오염 제외
    lo, hi = pd.Period(months[0], "M").to_timestamp(), pd.Period(months[-1], "M").to_timestamp(how="end")
    others = all_events[(all_events["event_id"] != event["event_id"]) & all_events["event_dt"].between(lo, hi)]
    near_other = np.zeros(len(dongs), bool)
    for _, o in others.iterrows():
        near_other |= haversine_km(dongs["lat"].to_numpy(), dongs["lon"].to_numpy(), o["lat"], o["lon"]) <= control_buffer
    treated = {t for t in treated if t in dong_sales.index}
    y = dong_sales[months]
    valid = (y > 0).all(axis=1)
    pool = dongs["adm_cd"][(d > control_buffer) & ~near_other].tolist()
    pool = [p for p in pool if p in y.index and valid.get(p, False)]
    treated = [t for t in treated if valid.get(t, False)]
    if not treated or len(pool) < 5:
        raise ValueError("처치군 또는 대조군이 부족함")
    pre_m = months[:pre]
    norm = y.div(y[pre_m].mean(axis=1), axis=0)
    tr_agg = norm.loc[treated].mean()
    rmse = np.sqrt(((norm.loc[pool, pre_m] - tr_agg[pre_m]) ** 2).mean(axis=1))
    controls = rmse.nsmallest(n_controls).index.tolist()
    panel = y.loc[treated + controls].stack().rename("y").reset_index()
    panel.columns = ["unit", "month", "y"]
    panel["treated"] = panel["unit"].isin(treated).astype(int)
    panel["rel"] = [(pd.Period(m, "M") - ev_m).n for m in panel["month"]]
    return {"panel": panel, "treated": treated, "controls": controls, "pool_size": len(pool), "months": months,
            "event_month": ev_m.strftime("%Y-%m"), "excluded_by_other_events": int(near_other.sum())}


CAVEATS = [
    "오픈 효과(허니문): 개점 직후 몇 달은 판촉·호기심 수요로 과대 추정될 수 있음",
    "동시기 다른 이벤트 교란: 같은 기간 주변 다른 개폐점은 대조군에서 제외했지만 처치군 내부 교란은 남음",
    "신도시 입주 같은 인구 급변: 세대수 급증 지역은 추세가 달라 평행추세 가정이 깨질 수 있음",
    "선택 편향: 출점 입지는 성장 예상 지역을 골라서 정해지므로 처치군이 원래 더 성장했을 수 있음",
    "가맹점 소재지 기준 카드매출: 점포가 있는 행정동 매출은 오르고 주변 행정동은 빠지는 '이동'이 섞임",
]
