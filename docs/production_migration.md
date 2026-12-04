# 실전 전환 가이드 (Phase 4.5, PRD 부록 B)

PoC는 공공데이터(지금은 합성 데이터)로 **방법론과 파이프라인**을 검증한다. 실전에서는 Y를 자사 점포 매출로,
X를 전국 공공 + 구매 데이터로 바꾼다. 코어 코드는 그대로 두고 어댑터와 설정만 바꾸는 게 목표다.

## 1. 바뀌는 것과 그대로인 것

| 구분 | PoC (경기, 현재) | 실전 (전국) | 바꿀 곳 |
|---|---|---|---|
| 지역 | `region: gyeonggi` | `region: nationwide` | `config/sources.yaml` |
| Y | S2 행정동 카드매출 → Huff 배분 점포 추정매출 | 자사 점포 × 월 매출 | `StoreSalesAdapter._load()` |
| 학습 단위 | 수요 풀 + Huff 배분 (`models/train.py`) | 점포 직접 학습 (`models/store_direct.py`) + Huff로 잠식 | 타깃 `unit_type`으로 자동 분기 |
| 수요 피처 | 경기 카드 소비 | 카드사 구매 데이터 | `CardVendorAdapter._load()` |
| 인구 피처 | SGIS | SGIS + 통신사 유동인구 | `TelcoFootfallAdapter._load()` |
| 상권 정의 | 반경 / 근사 isochrone / 그린 다각형 | 멤버십 실측 상권 | `MembershipTradeAreaAdapter._load()` |
| Huff λ 보정 | 행정동 매출 합계 | 실측 고객 거리 분포 (`lambda_from_membership`) | 멤버십 어댑터 유무로 분기 |
| 검증 | 공간 CV (시군 Group K-Fold) | 공간 CV + **신규점 백테스트** | 새 스크립트 필요 |

## 2. 지금 검증된 것

- `tests/test_adapters.py::test_nationwide_store_direct_pipeline_runs_on_mocks`:
  `region: nationwide` 설정에서 `StoreSalesAdapter`·`CardVendorAdapter`·`TelcoFootfallAdapter` mock으로
  점포 직접 학습 경로가 끝까지 돈다 (전국 범위 좌표, 공간 블록 CV).
- `test_membership_lambda_calibration`: 멤버십 거리 분포에서 λ를 정확히 복원한다.
- 실전 어댑터는 mock 없이 부르면 `NotImplementedError`로 멈춘다 (사내 데이터가 PoC에 섞이지 않게).

## 3. 전환 체크리스트

- [ ] **데이터 확보**: 자사 점포 매출(점포코드, 월, 매출, 면적, 업태), 점포 마스터(좌표, 개점·리뉴얼·폐점일)
- [ ] **구매 데이터 계약**: 카드사·통신사 데이터 이용 범위 (내부 분석 한정 여부, 2차 가공물 공유 가능 여부, 보관 기간)
- [ ] **개인정보**: 멤버십 주소 활용 동의 범위. 외부 데이터와 결합하면 가명정보 결합 절차(결합전문기관 경유 여부)
- [ ] **보안**: 이 PoC 코드를 사내 환경으로 옮길 때 외부 저장소·개인 계정에 사내 데이터가 남지 않게 분리
      (`data/`는 `.gitignore` 처리돼 있음)
- [ ] **어댑터 구현**: 위 4개 어댑터의 `_load()`를 사내 조회로 교체. 표준 스키마는 `adapters/base.py`
- [ ] **백테스트**: 과거 출점 시점(as_of) 데이터로 예측 → 실적 비교. `area_features(as_of=...)`가 시점 정합을 지원함
- [ ] **품의 연계**: 품의서 예상매출 · 모델 예측치 · 실적을 한 테이블에 저장해 사후 추적 (`pred_result` 확장)
- [ ] **포트폴리오 확장**: 같은 효과측정 엔진(F4)으로 리뉴얼 효과, 폐점·업태전환 판단

## 4. 워크샵 질문 (현업)

- 점포개발팀이 지금 사는 외부 데이터와 계약 범위는?
- 멤버십 주소를 상권 분석 목적으로 쓸 수 있게 동의가 받아져 있나?
- 과거 출점 품의서의 예상매출이 시스템에 남아 있나, 문서로만 있나?
- 잠식은 점포 KPI로 볼 건가, 전사 순증으로 볼 건가?
- 출점 판단 기준이 매출인가, 점포 공헌이익인가? (공헌이익이면 임대료·인건비 모델이 추가로 필요)
