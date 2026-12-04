---
title: 출점·상권분석 효과측정 POC
emoji: 🗺️
colorFrom: green
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
short_description: 지도 기반 출점 매출 예측과 개폐점 효과측정 (합성 데이터)
---

# 슈퍼 맵기반 출점 및 상권분석 효과측정 POC (경기도)

지도에서 후보지를 찍으면 **예상 매출·객수·객단가(P10/P50/P90), 1/2/3차 상권 요약, 경쟁점, 자사점 잠식, 상권 추세**가 나오고,
대형마트·SSM **개점/폐점이 주변 행정동 소비에 준 효과**를 DiD와 합성통제로 측정하는 프로토타입이다.

> ⚠️ **지금은 합성(가짜) 데이터로 돈다.** 31개 시군 이름과 대략적 위치·인구 규모만 현실을 흉내 냈고,
> 행정동("○○시 합성NN동"), 점포(가상 브랜드), 매출은 전부 난수다. 숫자는 파이프라인 검증용이며 실제 상권과 무관하다.
> 실데이터 전환은 [docs/data_sources.md](docs/data_sources.md) 참고.

요구사항: 내부 PRD 문서 (이 저장소에는 포함하지 않음)

## 실행

```bash
uv sync                                   # Python 3.11~3.12, 패키지 설치
uv run slp-generate                       # 합성 데이터 → data/raw/synthetic/gyeonggi/   (~15초)
uv run slp-build                          # Phase 1: 정제·H3 조인·안분 → data/processed/slp.duckdb (~5초)
uv run slp-train                          # Huff 보정 + LightGBM + 공간 CV → data/processed/models, docs/model_report.md (~30초)
uv run slp-api                            # 지도 UI (FastAPI + MapLibre) → http://127.0.0.1:8600
uv run streamlit run src/slp/app/streamlit_app.py   # 같은 기능의 Streamlit 판 → http://localhost:8501
uv run pytest                             # 22개 테스트
```

Windows 콘솔에서 한글이 깨지면 `PYTHONUTF8=1`을 설정한다. 지적편집도는 `.env`에 `VWORLD_KEY`가 있을 때만 나온다 (`.env.example` 참고).

## 화면

프론트엔드가 두 개다. 엔진(`features`·`models`·`causal`)은 같고 화면만 다르다.

- **`web/` (FastAPI + MapLibre, 권장)**: `src/slp/api/server.py`가 JSON API와 정적 파일을 같이 서빙한다. 툴바가 지도 안에 붙어 있고, 반경 원 그리기·다각형·거리 재기가 지도 위에서 바로 된다. 빌드 단계 없는 HTML/CSS/JS(ES module).
- **Streamlit**: 같은 기능을 Python만으로. 다각형 그리기는 folium Draw 플러그인을 쓴다.

디자인 토큰(배경 #ebe5e3, 글자 #2b2622, 실행 #0f7d45, 증가 #b3261e / 감소 #1f5fa8, Geist + Pretendard)은 두 판이 같다. 폰트는 CDN에서 받으므로 오프라인이면 시스템 폰트로 바뀐다.

| 탭 | 내용 |
|---|---|
| 출점 분석 | 지도 클릭 → 결과 패널(주소·용도지역·추세 배지·예상 매출/객수/객단가·잠식 후 순증·3개 방법 비교·상권 요약·단지 TOP5), 하단 탭 [추세 · 시간대·요일 · SHAP · 유사점포 · 잠식 · 경쟁점·단지], 저장·PDF·Excel·CSV·인쇄·공유 URL |
| 후보지 비교 | 저장한 후보지 비교표(US-6), 예상 매출 범위 차트, 지도에서 다시 열기, 삭제 |
| 효과 측정 | 이벤트 선택 → DiD 순효과·이벤트 스터디 그래프·평행추세 검정, 합성통제 반사실·위약검정, 처치/대조 지도, 주의사항 |
| 데이터·모델 | 품질 리포트, 어댑터 구성, 모델 리포트 |

지도 도구: 테마 레이어(행정동 소비 단계구분도, 매출 증감 분포도+기준월 슬라이더, H3 세대 히트맵, 경쟁점, 자사점, 단지, S1 상권, 유사점포, 지적편집도),
반경(사이드바 슬라이더 또는 원 그리기), 면적(다각형 그리기 → "이 영역을 상권으로 사용"), 거리(선 그리기·측정 도구), 거리뷰(카카오·네이버 링크), 전체화면.

## 방법론

**공간 단위.** 모든 데이터를 H3 res 9(약 0.1㎢)로 맞춘다. 행정동 값 → 셀은 세대 가중 안분(합계 보존 테스트 있음).

**수요 풀.** S2는 가맹점 소재지 기준이라 "점포가 있는 동"의 매출이다. 거주지 기준 수요로 쓰려고 시군 합계를 세대 × 구매력(아파트 가격^0.3)으로 셀에 안분했다.

**Huff 모델.** P(셀→점포) = 면적^α / 거리^λ 정규화. 포맷별 도달거리(대형마트 8km, SSM·식자재 5km, 슈퍼 2km). λ·α는 Huff로 배분한 점포 매출을 행정동별로 합친 값이 S2 관측치에 맞도록 보정 → **λ=1.86, α=0.86** (합성 데이터의 참값 1.8 / 0.85).

**점포 단위 타깃 (pseudo label).** 공공데이터엔 점포 매출이 없어서, Huff 배분값을 행정동 × 업종(R01 대형마트 / R02 그 외) 관측 합계에 맞게 다시 나눈 값을 점포 추정매출로 쓴다. 합성 정답 대비 WAPE 0.08.

**ML.** LightGBM 분위수 회귀(P10/P50/P90), 피처 54개(1/2/3차 상권별 세대·인구·종사자·수요·가격·1인가구·연령·세대증감·입주·포맷별 경쟁점 수·경쟁 면적, 최근접 대형 경쟁점 거리, 상권 L3M YoY, 세대 YoY, 경쟁점 순증). 타깃은 log 매출 − α·log 면적(포맷 간 규모 차이 제거). 피처는 타깃 기간 직전 월(2024-12) 기준으로 계산해 시점 정합을 지킨다. 분위 구간은 CQR로 80% 커버리지에 맞춘다.

**검증.** 시군 단위 Group K-Fold 공간 CV (랜덤 CV 안 씀).

| 구분 | n | WAPE | MAPE | P10~P90 커버리지 |
|---|---|---|---|---|
| 전체 | 3,143 | 0.170 | 0.187 | 0.80 |
| 대형마트 / SSM / 식자재 / 슈퍼 | 83 / 331 / 344 / 2,385 | 0.17 / 0.16 / 0.15 / 0.19 | | 0.88 / 0.83 / 0.76 / 0.80 |

**유사점포법.** 같은 포맷 점포를 표준화 피처 유클리드 거리로 TOP10 → 유사도 가중평균, 면적 차이는 (면적비)^α로 보정.

**객수·객단가.** 객단가 = S3 `매출/건수`(1·2차 상권 행정동 가중), 객수 = 매출 ÷ 객단가. 카드 결제건수 기반 대용치.

**잠식.** 후보지 도달 범위 셀에 대해 신규점 투입 전/후 Huff를 다시 계산해 자사점 감소액을 구한다. 순증 = 총매출 − 잠식액. 패널의 잠식액은 Huff 잠식률을 ML P50에 곱한 값.

**추세 (F7).** MoM, MoM-2, L3M vs P3M, YoY, L3M YoY, YTD YoY, 3MMA, 상대성장(경기도 대비). 판정 룰은 `config/trend_rules.yaml`. 지도 증감 분포도는 `mart_trend` 사전 계산 테이블을 쓴다.

**효과 측정 (F4).** 처치 = 이벤트 점포 반경 내 행정동(또는 점포 소재 행정동만), 대조 = 버퍼 밖 + 같은 기간 다른 이벤트 근처 제외 + 사전 추세가 비슷한 상위 30개.
- DiD: 행정동·월 고정효과 이벤트 스터디, 행정동 군집 표준오차 (처치 3개 미만이면 HC1 + 경고). 평행추세는 사전기간 추세 기울기 검정(메인)과 사전 계수 결합 F검정(참고).
- 합성통제: 사전기간 정규화 시계열 적합(w ≥ 0, Σw = 1)을 SLSQP로 직접 구현 (`pysyncon` 대신), 공간 위약검정으로 p값·근사 신뢰구간.

## 구조

```
config/          sources.yaml (지역·어댑터·업종코드), trend_rules.yaml
src/slp/
  adapters/      base.py(표준 스키마) · gyeonggi.py(PoC) · production_mock.py(실전 자리) · registry.py
  ingest/        synthetic_gyeonggi.py (합성 데이터 생성기)
  pipeline/      build.py (Phase 1 → DuckDB)
  geo/           h3grid.py · dasymetric.py · proj.py
  features/      site.py (상권 생성·피처·요약) · trend.py (F7)
  models/        huff.py · train.py · predict.py · store_direct.py (실전 점포 직접 학습)
  causal/        events.py · did.py · synth.py
  api/           server.py (FastAPI: /api/meta·predict·effect·sites·layers·report, web/ 서빙)
  app/           streamlit_app.py · report.py (PDF/Excel)
web/             index.html · app.css · app.js (MapLibre 지도 UI) · assets/ (디자인 시스템·모션)
tests/           geo · huff · trend · causal · adapters(Phase 4.5 mock) · end_to_end · api
docs/            data_sources.md · model_report.md · production_migration.md
```

## Phase 완료 기준 점검

| Phase | 결과 |
|---|---|
| 0. 데이터 검증 | ⚠️ **실데이터 미수행.** 합성 데이터로 대체하고, 4가지 질문의 가정과 확인 방법을 `docs/data_sources.md`에 정리 |
| 1. 데이터 기반 | ✅ PRD 5장 테이블 DuckDB 적재(+`fact_h3_demand`, `h3_adm_map` 등). 31개 시군, 행정동 547, H3 12,636셀, 84개월, 결측률 0, 안분 합계 보존 → `data/processed/quality_report.json`. 행정동 소비 단계구분도 |
| 2. 예측 MVP | ✅ 클릭 → 예상 매출·객수·객단가(P10/P50/P90) + 1/2/3차 요약, **계산 0.3초**. 공간 CV WAPE 0.17, SHAP 표시 |
| 2.5. Huff & 잠식 | ✅ 보정 결과 `docs/model_report.md`, 자사 브랜드 지정 → 잠식 표·순증 |
| 2.6. 상권 트렌드 | ✅ `mart_trend` 사전 계산, 추세 배지·[추세] 탭, 증감 분포도(지표·기준월), YoY/L3M YoY/상대성장 테스트 통과 |
| 2.7. 지도 도구 | ✅ 반경·면적·거리, 다각형 상권 재계산, 시간대·요일 탭, 저장·비교표, PDF/Excel/CSV, 공유 URL 복원. △ 지적편집도는 VWorld 키 필요, 거리뷰는 외부 링크, isochrone은 반경 근사 |
| 3. 효과측정 | ✅ 69개 이벤트, DiD 이벤트 스터디 + 평행추세 검정 + 합성통제(위약검정) |
| 4. 마무리 | ✅ 비교표, README(이 문서) |
| 4.5. 실전 전환 준비 | ✅ 실전 어댑터 4종 mock, `region: nationwide`로 점포 직접 학습 경로 테스트, `docs/production_migration.md` |

## 한계

- **합성 데이터**: 생성 규칙(Huff 진실 모델)과 분석 모델이 같은 구조라 성능이 실제보다 좋게 나온다. 실데이터에서 다시 검증해야 한다.
- **카드매출**: 현금·일부 간편결제가 빠지고, 물가·결제수단 변화가 명목 성장에 섞인다 (상대성장을 메인 지표로 쓰는 이유).
- **추정매출(pseudo label)**: 점포 실매출이 아니라 Huff 배분 결과라 Huff 가정(면적·거리만으로 선택)이 틀리면 타깃도 틀린다.
- **행정동 안분 오차**: 행정동 매출을 세대 비례로 셀에 나누므로 동 내부 편차를 못 잡는다.
- **가맹점 소재지 기준**: 개점 효과에 "주변 동에서 옮겨 온 매출"이 섞인다. 효과 측정에서 처치군을 반경 전체로 잡아야 순효과에 가깝다.
- **isochrone**: OSMnx 도로망 대신 평균 속도 반경으로 근사. 지적편집도·로드뷰 SDK는 키가 있어야 한다.
- **Streamlit 지도**: 다각형을 그릴 때 클릭이 후보지 이동으로 잡히지 않도록 다각형 모드에서는 클릭 이동을 막았다. 그래서 PRD 7장 판단 포인트대로 FastAPI + MapLibre 판(`web/`)을 따로 만들었다.
- **web/ 판**: 배경지도는 OSM 공용 타일이라 대량 사용·상용 배포에는 자체 타일 서버나 상용 타일로 바꿔야 한다. 후보지 저장은 DuckDB 파일 하나에 쓰므로 여러 사람이 동시에 쓰는 용도가 아니다.
- **합성 행정동 경계**: 행정동 폴리곤이 세대가 있는 H3 셀의 합이라, 지도 단계구분도에 빈 곳(산·공원·세대 없는 셀)이 생긴다.
