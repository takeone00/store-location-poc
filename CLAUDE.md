# 작업 규칙 (PRD 11장)

- PRD: `../슈퍼 맵기반 출점 및 상권분석 효과측정 POC.md`
- Phase 순서를 지킨다. 한 Phase가 끝나면 완료 기준 체크 결과를 요약하고 멈춘다.
- 데이터 소스 스펙이 PRD와 다르면 추측하지 말고 실제 응답을 근거로 수정 제안한다.
- `data/raw/`는 절대 수정하지 않는다. 모든 가공은 재실행 가능한 스크립트(`slp-build`, `slp-train`)로 한다.
- API 키와 `.env`는 커밋하지 않는다.
- 함수 단위로 pytest를 작성한다. H3 변환, 행정동 안분 합계 보존, Huff 확률 합 = 1, DiD 계산은 필수.
- 모델 결과에는 항상 데이터 기준 기간과 학습 범위를 함께 출력한다.
- 회사 내부 데이터는 쓰지 않는다. 실전 어댑터는 인터페이스와 mock만 만든다.
- 코어 모듈(geo, features, models, causal, app)은 특정 데이터 소스나 지역을 직접 참조하지 않는다.
  반드시 `slp.adapters.registry`와 `config/sources.yaml`을 거친다.
- `data/raw/synthetic/*/_truth/`(합성 정답)는 검증·테스트에서만 읽는다. 앱과 모델 학습에서는 읽지 않는다.

## 명령
- `uv run slp-generate` → 합성 데이터, `uv run slp-build` → DuckDB, `uv run slp-train` → 모델
- `uv run pytest`, `uv run ruff check src tests`
- `uv run streamlit run src/slp/app/streamlit_app.py`
